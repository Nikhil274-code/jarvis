"""What a yes is for: one action, exactly as it was asked about, used once and soon.

Made when the question is asked (Approval.of), held against the call that is about to run (covers). Another action, other words, a file that
changed, another app or window in front of something that works on what is in front, a new request, another way of answering (voice, keyboard,
phone) or too much time in between: the yes is void and nothing runs. The gate itself is Agent._run_tool.
"""

import hashlib
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field

GOOD_FOR = 60.0   # seconds; for several things approved together it is looked at as each begins
OURS = ("_agreed", "_prepared")   # put in by the gate itself after the yes; they change nothing about the action
# Work on whatever is in front: approved with one window there, they must not land in another.
IN_FRONT = frozenset({"type_text", "press_keys", "click", "paste_earlier_copy", "fill_my_details", "type_saved_detail", "delete_typed_text", "write_code", "submit_form",
                      "repeat_input", "hold_keys", "type_chat_message", "send_chat_message", "clear_chat_message", "delete_sent_message", "use_item"})
# Can't be taken back, or reaches somebody else: here a yes from an uncertain voice is not enough (confirm.sure_of).
SERIOUS = frozenset({"run_shell", "run_applescript", "run_file", "there_run", "clean_downloads", "file_college_work", "apply_code_fix", "add_rule", "submit_form",
                     "message_chat", "send_chat_message", "send_message", "send_email", "send_to_phone", "send_file_chat", "call_chat"})
SERIOUS_RE = re.compile(r"(?:^|_)(?:delete|remove|trash|erase|empty|uninstall|wipe)(?:_|$)")
UNDONE_EASILY = frozenset({"delete_typed_text"})


def serious(name: str, args: dict) -> bool:
    if name in ("message_chat", "send_message") and args.get("send") is False or name in UNDONE_EASILY:
        return False
    if name == "press_keys":   # Return may send, Command-Delete throws away
        return bool({"return", "enter", "delete", "backspace"} & set(re.split(r"[+\s]+", str(args.get("keys", "")).lower())))
    if name == "click":
        from jarvis.procedures import FINAL
        return bool(FINAL.search(" ".join(str(v) for v in args.values())))
    if name == "run_routine":
        from jarvis.tools import routines
        return any(serious(step, given) for step, given in routines.steps(args["name"], args.get("time", "")))
    return name in SERIOUS or bool(SERIOUS_RE.search(name))


def _files(args: dict) -> list:
    """Files the arguments name, as they are now: "run it" was said about what stood in them then."""
    found = []
    for v in args.values():
        for one in v if isinstance(v, (list, tuple)) else [v]:
            if isinstance(one, (str, os.PathLike)) and str(one).startswith(("/", "~")) and len(str(one)) < 1000 and "\n" not in str(one):
                try:
                    st = os.stat(os.path.expanduser(one))
                    # Of a folder only that it is the same one: a download arriving in it changes nothing about opening it.
                    found.append([str(one), st.st_ino] + ([] if stat.S_ISDIR(st.st_mode) else [st.st_size, st.st_mtime_ns]))
                except OSError:
                    found.append([str(one), None])
    return found


def digest(name: str, args: dict) -> str:
    kept = {k: v for k, v in args.items() if k not in OURS}
    return hashlib.sha256(json.dumps([name, kept, _files(kept)], sort_keys=True, default=str).encode()).hexdigest()


def in_front() -> tuple | None:
    """(app, window number) on top; None when that can't be told."""
    from jarvis import focus
    try:
        now = focus.moment()
        return (now["app"], now["window"]) if now["window"] is not None else None
    except Exception as e:
        print(f"[approval] can't see what is in front: {type(e).__name__}: {e}")
        return None


@dataclass
class Approval:
    action: str
    what: str              # digest of the action with its final words and files
    question: str          # what was asked, word for word
    session: tuple         # the request it belongs to, and who was asked (voice, typed, phone)
    front: tuple | None = None
    asked_at: float = field(default_factory=time.monotonic)
    said_at: float = 0.0   # when the yes came; 0: not yet
    used: bool = False

    @classmethod
    def of(cls, name: str, args: dict, question: str, session: tuple) -> "Approval":
        return cls(name, digest(name, args), question, session, in_front() if name in IN_FRONT else None)

    def given(self) -> "Approval":
        self.said_at = time.monotonic()
        return self

    def amended(self, name: str, args: dict) -> "Approval":
        """The answer itself changed it ("yes, but make it shorter"): the yes is for that, with everything else as it was."""
        self.what = digest(name, args) if name == self.action else ""
        return self

    def covers(self, name: str, args: dict, session: tuple) -> str:
        """"" when this yes is for exactly this, now; else what changed, for the user. Asking uses it up, whatever the answer."""
        used, self.used = self.used, True
        if used or session != self.session or name != self.action:
            return "That yes was for something else, so I haven't done it."
        if digest(name, args) != self.what:
            return "It changed after I asked you, so I haven't done it."
        return self.stale()

    def stale(self) -> str:
        """Whether the yes is too old, or something else is in front now of what works on what is in front."""
        if not self.said_at or time.monotonic() - self.said_at > GOOD_FOR:
            return "That yes is too old by now, so I haven't done it."
        if self.front and (now := in_front()) and now != self.front:
            return f"You've gone from {self.front[0]} to {now[0]} since I asked, so I haven't done it." if now[0] != self.front[0] else \
                f"Another {now[0]} window is in front now, so I haven't done it."
        return ""
