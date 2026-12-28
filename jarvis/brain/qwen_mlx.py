"""Qwen3.5 run in-process with mlx-vlm. Loading, prompt reuse and streaming are Gemma's code
(gemma_mlx.py); only Qwen's prompt layout and output format differ."""

import re

from mlx_vlm.tools.parsers.qwen3_coder import parse_tool_call

from jarvis.brain.base import BrainReply, ToolCall
from jarvis.brain.gemma_mlx import GemmaMLXBrain

TOOL_CALL_RE = re.compile(r"<tool_call>.*?</tool_call>", re.DOTALL)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
SPECIAL_RE = re.compile(r"<\|[a-z_]+\|>|</?think>")
DUMMY_USER = {"role": "user", "content": "."}


class QwenMLXBrain(GemmaMLXBrain):
    THINKING_STARTS = ()  # Gemma's
    def _render(self, messages, tools, fixed):
        # Qwen's template writes the tool list before the system text, so the tools stay in the
        # reusable prefix as they are. Thinking is off: it adds seconds to every reply.
        return self._processor.apply_chat_template(messages, tools=tools, add_generation_prompt=True,
                                                   tokenize=False, enable_thinking=False)

    def _place_volatile(self, messages, tools):
        if not (tools and messages and messages[0]["role"] == "system" and "volatile" in messages[0]):
            return [{k: v for k, v in m.items() if k != "volatile"} for m in messages], ""
        system = messages[0]
        fixed = system["content"].strip()
        self._prefix_spec = (fixed, tools)
        return [{"role": "system", "content": f"{fixed}\n{system['volatile']}"}] + messages[1:], fixed

    def _prefix_text(self, fixed, tools):
        text = self._render([{"role": "system", "content": fixed}, DUMMY_USER], tools, fixed)
        return text[:text.index(fixed) + len(fixed)]

    def write_text(self, messages, max_tokens=1500):
        raw = self._generate(messages, [], [], None, max_tokens)
        return SPECIAL_RE.sub("", THINK_RE.sub("", raw)).strip()

    def _parse(self, raw, tools):
        calls = []
        for block in TOOL_CALL_RE.findall(raw):
            try:
                parsed = parse_tool_call(block.removeprefix("<tool_call>").removesuffix("</tool_call>").strip(),
                                         tools)
            except (ValueError, SyntaxError) as e:
                raise ValueError(f"Model produced an unreadable tool call {block!r}: {e}") from e
            calls.append(ToolCall(name=parsed["name"], arguments=parsed["arguments"]))
        text = THINK_RE.sub("", TOOL_CALL_RE.sub("", raw))
        if not calls and "<function=" in text:
            raise ValueError(f"Model wrote a tool call as plain text: {text[:120]!r}")
        return BrainReply(text=SPECIAL_RE.sub("", text).strip(), tool_calls=calls)

    def _visible(self, raw):
        text = THINK_RE.sub("", TOOL_CALL_RE.sub("", raw))
        if "<think>" in text:
            return ""
        cut = text.find("<")
        return (text if cut < 0 else text[:cut]).strip()
