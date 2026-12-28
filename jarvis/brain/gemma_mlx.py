"""Gemma 4 (or any mlx-vlm model) run in-process on the Apple GPU."""

import copy
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mlx.core as mx
from mlx_vlm import stream_generate
from mlx_vlm.utils import (get_model_and_args, get_model_path, load_config, load_image_processor, load_model,
                           load_processor)
from mlx_vlm.generate import PromptCacheState
from mlx_vlm.generate.dispatch import _prepare_generation_inputs
from mlx_vlm.models import cache as mlx_cache
from mlx_vlm.tools.parsers.gemma4 import parse_tool_call

from jarvis.brain.base import BrainReply, ToolCall
from jarvis.config import ROOT

PREFIX_DIR = ROOT / "data" / "prompt_cache"
TIMING = os.environ.get("JARVIS_TIMING") == "1"  # per-call timings, for speed checks
KEEP_PREFIXES = 4   # prefixes held in memory (the area chooser plus recently used areas)
KEEP_ON_DISK = 60   # about 3.5 GB. 30 was fewer than the pairs of areas in use: the same lists were read again and again, 1-2 s each (2026-12-20)
EMBEDDING_ON_DISK = True  # set from config brain.embedding_on_disk (jarvis/brain/disk_embedding.py)

TOOL_CALL_START = "<|tool_call>call:"
TOOL_CALL_RE = re.compile(r"<\|tool_call>.*?<tool_call\|>", re.DOTALL)
# Gemma 4 can emit a thinking channel; it is never spoken.
# Asked not to think, it sometimes writes its thinking out anyway, without the markers: 400 tokens, 10 s (2026-12-20).
LEAKED_RE = re.compile(r"\s*(?:<\|channel>)?thought\s*\n", re.I)
CHANNEL_RE = re.compile(r"<\|channel>.*?<channel\|>", re.DOTALL)
BARE_CALL_RE = re.compile(r"\s*call:\w+\s*\{")


class GemmaMLXBrain:
    # How thinking begins, with and without its marker. Held back as the first token only: caught afterwards, the reply was thrown away and
    # asked for again.
    THINKING_STARTS = ("<|channel>", "thought")

    def __init__(self, config: dict):
        bc = config["brain"]
        self.model_id = bc["model"]
        global EMBEDDING_ON_DISK
        EMBEDDING_ON_DISK = bool(bc.get("embedding_on_disk", True))
        self.max_tokens = int(bc["max_tokens"])
        # Sampling temperature for replies that may call a tool, and for plain-text tasks (code, narrow
        # questions). Gemma's own default is 1.0, which sent the same request to different tools.
        self.temperature = float(bc.get("temperature", 1.0))
        self.text_temperature = float(bc.get("text_temperature", self.temperature))
        self.creative_temperature = float(bc.get("creative_temperature", 0.8))
        self._model = None
        self._processor = None
        # The fixed start of every prompt (system prompt + tool list, ~7,300 tokens, ~6.7 s to read)
        # is read once; each call continues from a copy of that work. See _fixed_prefix().
        # Several fixed prefixes (the area chooser's and each area's tool list, jarvis/router.py), newest last.
        self._prefixes: dict[str, tuple[list[int], list]] = {}  # text -> (token ids, KV cache)
        self._prefix_spec: tuple[str, list] | None = None  # (fixed system text, tools) last used
        self._warm_spec: tuple[dict, list] | None = None  # see warm_prefix()
        self._lock = threading.Lock()
        self._loader: threading.Thread | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self):
        with self._lock:
            if self._model is None:
                self._model, self._processor = _load_model(self.model_id)
            if self._prefix_spec is None and self._warm_spec is not None:
                self._place_volatile([self._warm_spec[0]], self._warm_spec[1])
            # After an idle unload, rebuild the fixed prefix while the user is still talking.
            if not self._prefixes and self._prefix_spec is not None:
                self._fixed_prefix(self._prefix_text(*self._prefix_spec))

    def warm_prefix(self, system: dict, tools: list):
        """The last request's system message and tools: a fresh model process rebuilds their saved
        prompt prefix while loading, as the in-process brain did after an idle unload."""
        if self._prefix_spec is None:
            self._warm_spec = (system, tools)

    def preload(self):
        if self.loaded or (self._loader and self._loader.is_alive()):
            return
        self._loader = threading.Thread(target=self._load, name="brain-load", daemon=True)
        self._loader.start()

    def unload(self):
        if self._loader and self._loader.is_alive():
            self._loader.join()
        with self._lock:
            self._model = self._processor = None
            self._prefixes.clear()
            mx.clear_cache()

    def chat(self, messages: list[dict], tools: list[dict], images: list[str],
             on_text=None, force_tool: bool = False) -> BrainReply:
        """force_tool: the reply is started as a tool call, so the model can only choose which tool and how."""
        prefill = TOOL_CALL_START if force_tool and tools else ""
        raw = self._generate(messages, tools, images, on_text, self.max_tokens, self.temperature, prefill)
        if not prefill and LEAKED_RE.match(raw):
            print("[brain] it began to think aloud; stopped", flush=True)
            return BrainReply("", [])  # the agent asks for the action, or says what the tool found
        return self._parse(raw, tools)

    def write_text(self, messages: list[dict], max_tokens: int = 1500) -> str:
        """The reply as plain text with nothing stripped but the model's own markup: for code, which
        a tool call's quoted argument mangles and parse_reply's tag cleanup would cut (<div>)."""
        raw = CHANNEL_RE.sub("", self._generate(messages, [], [], None, max_tokens, self.text_temperature))
        return re.sub(r"(?:<turn\|>|<\|turn>|<end_of_turn>|<eos>)", "", raw).strip()

    # The parts below are tied to Gemma 4's output format; another model's brain overrides them.
    def _parse(self, raw: str, tools: list) -> BrainReply:
        return parse_reply(raw)

    def _visible(self, raw: str) -> str:
        return visible_text(raw)

    def _generate(self, messages, tools, images, on_text, max_tokens, temperature: float = 1.0,
                  prefill: str = "") -> str:
        if self._loader and self._loader.is_alive():
            self._loader.join()
        self._load()
        t0 = time.perf_counter()
        with self._lock:
            messages, fixed = self._place_volatile(messages, tools)
            prompt = self._render(messages, tools or None, fixed) + prefill
            reuse, expected = {}, 0
            # Screenshots go the plain way: the reuse path has only been checked on text.
            if fixed and not images and fixed in prompt:
                self._prefix_how = "memory"
                ids, kv = self._fixed_prefix(prompt[:prompt.index(fixed) + len(fixed)])
                state = PromptCacheState()
                state.token_ids, state.cache = list(ids), _copy_cache(kv)
                # Unchunked: mlx-vlm 0.8.3 slices Gemma 4's per-layer inputs by the cache's
                # absolute position when it prefills in chunks, which is wrong after a reused
                # prefix and garbles digits ("9:18 PM" read back as "9:80 PM").
                reuse, expected = {"prompt_cache_state": state, "prefill_step_size": None}, len(ids)
            if not prefill and (starts := self._thinking_starts(messages)):
                reuse["logits_processors"] = [_not_first(starts)]
            t_prefix, first = time.perf_counter(), None
            raw, last = prefill, None
            for piece in stream_generate(self._model, self._processor, prompt,
                                         image=images or None, max_tokens=max_tokens, temperature=temperature,
                                         **reuse):
                raw += piece.text
                last = piece
                first = first or time.perf_counter()
                if not prefill and LEAKED_RE.match(raw) and "<channel|>" not in raw:
                    break
                # on_text returns True once the reply has said all it will be allowed to say (the agent
                # speaks two sentences): generating the rest only kept the user waiting.
                if on_text and on_text(self._visible(raw)) is True:
                    break
            reused = "prompt_cache_state" in reuse
            if TIMING and last is not None:
                end = time.perf_counter()
                print(f"[timing] prefix {getattr(self, '_prefix_how', '-') if reused else 'none'} {t_prefix - t0:.2f}s | "
                      f"prompt {last.prompt_tokens} tok ({last.prompt_tokens - expected} new) to first token "
                      f"{(first or end) - t_prefix:.2f}s | {last.generation_tokens} out tok {end - (first or end):.2f}s", flush=True)
            if reused and last is not None and last.cached_tokens != expected:
                # flush: in the model process stdout is a pipe, and the process is stopped before its buffer is.
                print(f"[brain] fixed prompt not reused ({last.cached_tokens} of {expected} tokens); "
                      f"this reply was slower", flush=True)
        return raw

    def _thinking_starts(self, messages: list[dict]) -> list[int]:
        """The tokens to hold back, none of them a word the request itself has: "thought you'd be here" may be what is to be typed."""
        said = str(messages[-1].get("content", "")).lower() if messages else ""
        tokenizer = getattr(self._processor, "tokenizer", self._processor)
        ids = [tokenizer.convert_tokens_to_ids(t) for t in self.THINKING_STARTS if t not in said]
        return [i for i in ids if i is not None and i != tokenizer.unk_token_id]

    def _render(self, messages: list[dict], tools: list | None, fixed: str) -> str:
        # With a fixed prefix the tool list is already written into the system text.
        return self._processor.apply_chat_template(messages, tools=None if fixed else tools,
                                                   add_generation_prompt=True, tokenize=False)

    def _place_volatile(self, messages: list[dict], tools: list) -> tuple[list[dict], str]:
        """With a system message that has a "volatile" part (e.g. the time), writes the tool list
        into the system text and the volatile part after it. The template would put the tools
        after the whole system text, so anything changing there would end the reusable prefix
        before the ~2,000 tokens of tools. Returns the messages and the fixed text ("" = no reuse)."""
        if not (messages and messages[0]["role"] == "system" and "volatile" in messages[0]):
            return [{k: v for k, v in m.items() if k != "volatile"} for m in messages], ""
        system = messages[0]
        fixed = system["content"] + (self._tool_text(tools) if tools else "")
        self._prefix_spec = (fixed, tools)
        return [{"role": "system", "content": f"{fixed}\n{system['volatile']}"}] + messages[1:], fixed

    def _tool_text(self, tools: list) -> str:
        return tool_text(tools, self._processor)

    def _prefix_text(self, fixed: str, tools: list) -> str:
        """The rendered prompt up to the end of the fixed system text."""
        text = self._processor.apply_chat_template([{"role": "system", "content": fixed}], tools=None,
                                                   add_generation_prompt=False, tokenize=False)
        return text[:text.index(fixed) + len(fixed)]

    def _fixed_prefix(self, text: str) -> tuple[list[int], list]:
        """KV cache for exactly `text` (built once per text; call with the lock held). Reading the
        ~7,300 tokens takes ~6.7 s, and the model is freed after a minute idle, so the result is also
        kept on disk and read back in a fraction of a second on the next wake."""
        if text in self._prefixes:
            self._prefixes[text] = self._prefixes.pop(text)  # newest last
            return self._prefixes[text]
        path = PREFIX_DIR / f"{_prefix_key(self.model_id, text)}.safetensors"
        # Make room before materializing the next prefix. A hit above never evicts.
        if len(self._prefixes) >= KEEP_PREFIXES:
            self._prefixes.pop(next(iter(self._prefixes)))
        loaded = _read_prefix(path)
        if loaded:
            os.utime(path)  # the ones in use stay; the oldest unused goes
        self._prefix_how = "disk" if loaded else "built"
        if not loaded:
            ids = _prepare_generation_inputs(self._model, self._processor, text, None, None, None, {})[0]
            kv = mlx_cache.make_prompt_cache(self._model.language_model)
            # max_tokens=0 stops after reading the prompt, before any reply token enters the cache.
            for _ in stream_generate(self._model, self._processor, text, max_tokens=0, prompt_cache=kv):
                pass
            loaded = (ids.flatten().tolist(), kv)
            _write_prefix(path, *loaded)
        self._prefixes[text] = loaded
        return loaded


def _not_first(ids: list[int]):
    """For stream_generate: these tokens can't open the reply. From the second token on nothing is changed."""
    opened = False

    def hold_back(_tokens, logits):
        nonlocal opened
        if not opened:
            opened = True
            logits[..., mx.array(ids)] = -mx.inf
        return logits
    return hold_back


def _load_model(model_id: str):
    """mlx_vlm.load, with the processor (tokenizer: ~0.9 s of Python) read on a second thread while the
    weights load onto the GPU. Since the model runs in a fresh process each wake (jarvis/model_host.py),
    this load is on the wake-to-reply path; done one after the other it made a short request ~0.9 s slower."""
    path = get_model_path(model_id)
    config = load_config(path)
    get_model_and_args(config)  # imports the model's module, which registers its processor class
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="processor") as pool:
        # No MLX arrays are made here, so another thread is safe (MLX ties arrays to their thread).
        processor = pool.submit(load_processor, path, True, eos_token_ids=config.get("eos_token_id"))
        image_processor = pool.submit(load_image_processor, path)
        model = _load_without_audio(path)
        processor, image_processor = processor.result(), image_processor.result()
    if image_processor is not None:
        processor.image_processor = image_processor
    if hasattr(model, "attach_processor"):
        model.attach_processor(processor)
    return model, processor


def _load_without_audio(path):
    """Gemma 4 E4B comes with its own speech encoder (576 MB). Whisper does Jarvis's hearing, so it's never used:
    built without it, mlx-vlm skips those weights (2026-12-10, for the 8 GB budget)."""
    import mlx_vlm.utils as vlm_utils
    real = vlm_utils.load_config

    def no_audio(model_path, **kwargs):
        config = dict(real(model_path, **kwargs))
        config["audio_config"] = None
        return config
    vlm_utils.load_config = no_audio
    try:
        model = load_model(path, lazy=True)
    finally:
        vlm_utils.load_config = real
    if os.environ.get("JARVIS_PLE_IN_MEMORY") != "1" and EMBEDDING_ON_DISK:  # "1": the old way, for checks
        from jarvis.brain.disk_embedding import offload_per_layer_embedding
        config = real(path)
        if offload_per_layer_embedding(model, str(Path(path) / "model.safetensors"), config["quantization"]):
            print("[brain] per-layer embedding table read from disk (1.5 GB less memory)")
    from mlx_vlm.utils import evaluate_model
    evaluate_model(model)
    return model


def tool_text(tools: list, processor=None) -> str:
    """The tool declarations exactly as the chat template writes them into the system turn. Without a processor (the
    learning export) only the model's template is read, not its weights."""
    if processor is None:
        from transformers import AutoTokenizer
        from jarvis.config import load_config
        processor = AutoTokenizer.from_pretrained(load_config()["brain"]["model"], local_files_only=True)
    marker = "\x00JARVIS-SYSTEM\x00"
    text = processor.apply_chat_template([{"role": "system", "content": marker}], tools=tools,
                                         add_generation_prompt=False, tokenize=False)
    start = text.index(marker) + len(marker)
    return text[start:text.index("<turn|>", start)]


def _prefix_key(model_id: str, text: str) -> str:
    # The saved work is only valid for this exact model, library version and text.
    import mlx_vlm
    blob = "\x00".join([model_id, mlx_vlm.__version__, mx.__version__, text])
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def _write_prefix(path: Path, ids: list[int], kv: list):
    arrays, meta = {}, []
    for i, entry in enumerate(kv):
        state = entry.state
        for j, value in enumerate(state):
            arrays[f"{i}.{j}"] = value
        meta.append({"type": type(entry).__name__, "n": len(state), "meta": list(entry.meta_state)})
    PREFIX_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.safetensors")
    mx.save_safetensors(str(tmp), arrays, {"ids": json.dumps(ids), "layers": json.dumps(meta)})
    tmp.replace(path)
    # Older system prompts' copies are never used again: keep only the newest few.
    for old in sorted(PREFIX_DIR.glob("*.safetensors"), key=lambda f: f.stat().st_mtime)[:-KEEP_ON_DISK]:
        old.unlink()


def _read_prefix(path: Path) -> tuple[list[int], list] | None:
    if not path.exists():
        return None
    try:
        arrays, info = mx.load(str(path), return_metadata=True)
        # mx.load is lazy: the read would run later on whichever thread first uses the arrays, against
        # this thread's stream, which that thread doesn't have ("There is no Stream(cpu, N) in current
        # thread"). Jarvis loads on the brain-load thread and answers on another, so read it in now.
        mx.eval(list(arrays.values()))
        kv = []
        for i, layer in enumerate(json.loads(info["layers"])):
            state = tuple(arrays[f"{i}.{j}"] for j in range(layer["n"]))
            kv.append(getattr(mlx_cache, layer["type"]).from_state(state, layer["meta"]))
        return json.loads(info["ids"]), kv
    except Exception as e:  # a damaged or old-format file: read the prompt again and replace it
        print(f"[brain] saved prompt cache unreadable ({e}); rebuilding it")
        path.unlink(missing_ok=True)
        return None


def _copy_cache(entries: list) -> list:
    """A copy to continue from; generating writes into its cache, and the original must stay
    exactly the fixed prefix."""
    out = []
    for entry in entries:
        clone = copy.copy(entry)
        for name in ("keys", "values"):
            value = getattr(entry, name, None)
            if value is not None:
                # MLX slice assignment replaces the array's graph. A full slice gives
                # the writer a separate handle while sharing the immutable backing
                # storage until the first update. Never assign the original handle.
                view = value[:]
                setattr(clone, name, view if view is not value else mx.array(value))
        if isinstance(getattr(entry, "cache", None), list):
            # Linear-attention layers (Qwen3.5) keep their state in a list whose slots are replaced.
            clone.cache = list(entry.cache)
        out.append(clone)
    return out


def visible_text(raw: str) -> str:
    """The speakable part of a reply still being generated: finished tool calls and thinking
    blocks removed, and cut at any special-token markup that may still be open."""
    text = CHANNEL_RE.sub("", TOOL_CALL_RE.sub("", raw))
    if LEAKED_RE.match(text) or "thought\n".startswith(text.strip().lower()):
        return ""  # thinking without its markers, or the start of it
    if BARE_CALL_RE.match(text) or re.match(r"\s*\w+\(\{", text) or "call:".startswith(text.strip()) or text.lstrip().startswith(("{", "```")):
        return ""  # a tool call written out without its markers (or as JSON): never read it aloud
    cut = text.find("<")
    return text if cut < 0 else text[:cut]


JSON_CALL_RE = re.compile(r"^\s*(?:```(?:json)?\s*)?(\{.*\})\s*(?:```)?\s*$", re.DOTALL)


WRITTEN_CALL_RE = re.compile(r"^\s*(?P<name>\w+)\((?P<args>\{.*\})\)\s*$", re.DOTALL)


def _json_call(text: str) -> ToolCall | None:
    """'{"tool_name": "fix_code", "parameters": {}}' written as the reply (2026-12-13 routing check: "fix the bug in
    my code"). Taken as the call when it names a real tool; anything else stays text."""
    if written := WRITTEN_CALL_RE.match(text):  # 'Media_control({"action": "next"})' was read aloud (2026-12-20)
        from jarvis.tools.registry import TOOLS
        try:
            args = json.loads(written["args"])
        except ValueError:
            return None
        return ToolCall(name=written["name"].lower(), arguments=args) if written["name"].lower() in TOOLS and isinstance(args, dict) else None
    m = JSON_CALL_RE.match(text)
    if not m:
        return None
    try:
        data = json.loads(m[1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    name = next((data[k] for k in ("tool_name", "name", "tool", "function") if isinstance(data.get(k), str)), "")
    args = next((data[k] for k in ("parameters", "arguments", "args") if isinstance(data.get(k), dict)), {})
    from jarvis.tools.registry import TOOLS
    if name not in TOOLS:
        return None
    return ToolCall(name=name, arguments=args)


def parse_reply(raw: str) -> BrainReply:
    calls = []
    for block in TOOL_CALL_RE.findall(raw):
        try:
            parsed = parse_tool_call(block)
            arguments = json.loads(parsed["arguments"])
        except ValueError as e:
            raise ValueError(f"Model produced an unreadable tool call {block!r}: {e}") from e
        calls.append(ToolCall(name=parsed["name"], arguments=arguments))
    text = CHANNEL_RE.sub("", TOOL_CALL_RE.sub("", raw))
    if not calls and (json_call := _json_call(text)):
        print(f"[brain] took a tool call written as JSON text: {json_call.name}")
        return BrainReply(text="", tool_calls=[json_call])
    if not calls and BARE_CALL_RE.match(text):
        # Seen with code in the arguments: the call came out as text, was read aloud, and the model
        # then said it had typed it. Raising makes Jarvis say it got confused instead.
        raise ValueError(f"Model wrote a tool call as plain text: {text[:120]!r}")
    # Drop any leftover special tokens such as <turn|> or <|"|>.
    text = re.sub(r"<\|?[a-z_\"]+\|?>", "", text).strip()
    return BrainReply(text=text, tool_calls=calls)
