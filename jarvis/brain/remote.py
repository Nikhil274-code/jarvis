"""The brain as the main process sees it: every call runs in the model process (jarvis/model_host.py),
which ends at the idle unload and takes the model's libraries' memory with it."""

from jarvis.brain.base import BrainReply
from jarvis import model_host, stages


class RemoteBrain:
    def __init__(self, config: dict):
        bc = config["brain"]
        # The agent raises temperature for jokes and stories; it is sent with every chat.
        self.temperature = float(bc.get("temperature", 1.0))
        self.creative_temperature = float(bc.get("creative_temperature", 0.8))
        self._last_system: tuple[dict, list] | None = None  # see preload()

    def preload(self):
        # The last request's system prompt and tools, so the new process reads their saved prompt
        # prefix while the user is still talking rather than on the first reply.
        model_host.preload("brain", "preload", self._last_system)

    def unload(self):
        model_host.stop("brain")

    def chat(self, messages: list[dict], tools: list[dict], images: list[str], on_text=None,
             force_tool: bool = False) -> BrainReply:
        if tools and messages and messages[0]["role"] == "system" and "volatile" in messages[0]:
            self._last_system = (messages[0], tools)
        stages.question()
        return model_host.call("brain", "chat", messages, tools, images, self.temperature, force_tool,
                               on_text=on_text).result()

    def write_text(self, messages: list[dict], max_tokens: int = 1500) -> str:
        stages.question()
        return model_host.call("brain", "write_text", messages, max_tokens).result()
