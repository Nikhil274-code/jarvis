"""What every brain backend must provide, so the model can be swapped in config."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class ToolCall:
    name: str
    arguments: dict


@dataclass
class BrainReply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


class Brain(Protocol):
    def preload(self) -> None:
        """Start loading the model in the background (called on wake)."""

    def unload(self) -> None:
        """Free the model's memory."""

    def chat(self, messages: list[dict], tools: list[dict], images: list[str],
             on_text=None) -> BrainReply:
        """messages: OpenAI-style chat (system/user/assistant/tool). Content may be a list of
        {"type": "text"} / {"type": "image"} parts; `images` holds the file paths for the
        image parts, in order. on_text(text_so_far) is called as the reply is generated, with only
        the speakable text (no tool-call markup)."""

    def write_text(self, messages: list[dict], max_tokens: int = 1500) -> str:
        """A plain-text reply with no tools, nothing cleaned out of it (used to write code)."""
