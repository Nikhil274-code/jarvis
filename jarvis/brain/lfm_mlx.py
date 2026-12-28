"""LFM2.5 (Liquid AI) run in-process with mlx-vlm. Text only: it can't read screenshots. Loading,
prompt reuse and streaming are Gemma's code (gemma_mlx.py); only LFM's prompt layout and output
format differ."""

import json
import re

from mlx_vlm.tools.parsers.pythonic import parse_tool_call

from jarvis.brain.base import BrainReply, ToolCall
from jarvis.brain.gemma_mlx import GemmaMLXBrain

TOOL_CALL_RE = re.compile(r"<\|tool_call_start\|>(.*?)<\|tool_call_end\|>", re.DOTALL)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
SPECIAL_RE = re.compile(r"<\|[a-z_]+\|>|</?think>")


class LfmMLXBrain(GemmaMLXBrain):
    THINKING_STARTS = ()  # Gemma's
    def _tool_text(self, tools):
        # Written exactly as LFM's template would, so the system text + tools form one fixed prefix
        # and the changing time goes after them.
        return "\nList of tools: [" + ", ".join(json.dumps(t, ensure_ascii=False) for t in tools) + "]"

    def _render(self, messages, tools, fixed):
        # An empty thinking block up front: left to itself LFM reasons for 8-15 s before every reply.
        return super()._render(messages, tools, fixed) + "<think>\n</think>\n"

    def _prefix_text(self, fixed, tools):
        text = self._processor.apply_chat_template([{"role": "system", "content": fixed},
                                                    {"role": "user", "content": "."}],
                                                   tools=None, add_generation_prompt=False, tokenize=False)
        return text[:text.index(fixed) + len(fixed)]

    def _generate(self, messages, tools, images, on_text, max_tokens):
        if images:
            raise ValueError("This model can't read images")
        return super()._generate(messages, tools, images, on_text, max_tokens)

    def write_text(self, messages, max_tokens=1500):
        raw = self._generate(messages, [], [], None, max_tokens)
        return SPECIAL_RE.sub("", THINK_RE.sub("", raw)).strip()

    def _parse(self, raw, tools):
        calls = []
        for body in TOOL_CALL_RE.findall(raw):
            try:
                parsed = parse_tool_call(body)
            except (ValueError, SyntaxError) as e:
                raise ValueError(f"Model produced an unreadable tool call {body!r}: {e}") from e
            for p in parsed if isinstance(parsed, list) else [parsed]:
                calls.append(ToolCall(name=p["name"], arguments=p["arguments"]))
        text = THINK_RE.sub("", TOOL_CALL_RE.sub("", raw))
        if not calls and "<|tool_call_start|>" in text:
            raise ValueError(f"Model wrote an unfinished tool call: {text[:120]!r}")
        return BrainReply(text=SPECIAL_RE.sub("", text).strip(), tool_calls=calls)

    def _visible(self, raw):
        text = THINK_RE.sub("", TOOL_CALL_RE.sub("", raw))
        if "<think>" in text:
            return ""
        cut = text.find("<")
        return (text if cut < 0 else text[:cut]).strip()
