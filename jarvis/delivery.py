"""Whether anything is said once something was done. The user's standing wish (20 December 2026): what worked and can be seen is not
announced, on whatever way it was done (shortcut, model, plan, routine, follow-up). Decided from the tool, its status and the request,
before any words are made, never by filtering words afterwards.

deterministic: all of it. A tool that isn't named here speaks: better a word too many than a failure nobody hears of."""

import re

SILENT, SPOKEN, FAILED, PARTIAL, DECLINED = "SILENT_SUCCESS", "SPOKEN_ANSWER", "ACTION_FAILED", "PARTIAL_FAILURE", "APPROVAL_REQUIRED"

# Their result is on the screen or in the loudspeaker the moment they work. Not: sent messages, timers, saved notes, the clipboard, files
# put away, anything on another desktop. Those can't be seen.
OBSERVABLE = frozenset("""open_app quit_app open_chrome_profile open_url open_result browser_back open_on_site open_path open_found open_chat join_meeting
browser_search browser_new_tab switch_desktop there_show arrange_window click press_keys scroll use_item close_distraction
set_volume set_brightness brighten_screen dim_screen toggle_dark_mode sleep_display lock_screen media_control play_song_number
type_text type_in_app fill_my_details type_chat_message delete_typed_text clear_chat_message paste_earlier_copy
change_detail clear_detail undo_detail choose_email call_chat end_call hold_keys repeat_input stop_repeating directions_from_home""".split())
# What went into a box may be half of it: only what was seen there counts as seen.
NEEDS_PROOF = frozenset({"type_text", "type_in_app", "fill_my_details", "type_chat_message", "delete_typed_text", "clear_chat_message"})
# The user wants to hear it.
TELL_ME_RE = re.compile(r"\b(?:tell me|let me know|notify me|report back|(?<!\bi )say (?:when|once|so)|confirm|out loud|did (?:it|that) work)\b", re.I)
# "Open Notes and tell me once it's open": how to report, not a second thing to do. With it on the end, Notes was made a note (2026-12-22).
REPORT_RE = re.compile(r"[\s,]*\b(?:and|then)?\s*(?:please )?(?:tell me|let me know)\s+(?:when|once|as soon as|if)\s+(?:it|that|they|both|all)(?:['\u2019]s|['\u2019]re| is| are| has| have)?"
                       r"(?: been)?\s+(?:open(?:ed)?|closed?|done|ready|up|finished|work(?:s|ed)|running)[\s.!]*$", re.I)
# The tool's own sentence has something in it that isn't on the screen: "Chess wasn't open.", "it has an unsaved document".
NOTABLE_RE = re.compile(r"\?\s*$|\b(?:but|except|already|only|instead|unsaved|error|fail\w*|unable|no (?:music|app|window|list)|not|nothing|\w+n['\u2019]t)\b", re.I)


def without_report(request: str) -> str:
    return REPORT_RE.sub("", request)


def mode(request: str, name: str, result) -> str:
    """What the result calls for. result: a registry.ToolResult."""
    if result.declined:
        return DECLINED
    if result.status == "partial":
        return PARTIAL
    if result.failed or result.status in ("failed", "blocked", "held") or result.text.startswith("Error"):
        return FAILED
    if name == "run_routine":
        return SILENT if getattr(result, "observable", False) and not TELL_ME_RE.search(request) else SPOKEN
    if name == "use_item" and not result.text.startswith("Opened"):
        return SPOKEN  # its link copied, its price read: not on the screen
    if name in ("open_result", "browser_back") and getattr(result, "hushed", None) is False:
        return SPOKEN  # the tab it changed isn't the one the user is looking at (jarvis/browser_context.py in_view)
    if name not in OBSERVABLE or result.status == "unconfirmed" or name in NEEDS_PROOF and result.status != "verified":
        return SPOKEN
    return SPOKEN if TELL_ME_RE.search(request) or NOTABLE_RE.search(result.text) else SILENT


# ---- is anything of the request left to do -------------------------------------------------------------------------
PART_RE = re.compile(r"\s*(?:,\s*)?\b(?:and then|and also|then|and|after that|also)\b\s*|\s*[,;]\s+|(?<=\w)[.!]\s+", re.I)
FILLER = frozenset("okay ok so then now please jarvis hey just and also well right um uh thanks thank you too".split())


def parts(request: str) -> list[str]:
    """The pieces a request falls into, small talk dropped: "Okay, open Safari then." is one."""
    return [p.strip(" .,!?") for p in PART_RE.split(request) if p and set(re.findall(r"[\w']+", p.lower())) - FILLER]


ADMITS_RE = re.compile(r"\b(?:couldn|can|didn|won|wasn|isn|doesn|haven|don)['\u2019]?t\b|\b(?:cannot|could not|did not|failed|unable|error|not|no|nothing)\b", re.I)


def admits(reply: str) -> bool:
    """The words own up to something not having worked."""
    return bool(ADMITS_RE.search(reply))


def adds_nothing(request: str, reply: str) -> bool:
    """The model's closing words after steps that could all be seen carry nothing new ("Safari is open.")."""
    return not (reply.rstrip().endswith("?") or request.rstrip().endswith("?") or NOTABLE_RE.search(reply) or TELL_ME_RE.search(request)
                or len(reply.split()) > 25)


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


_plain = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())


def forgotten(request: str, calls: list, verb_re) -> list[str]:
    """Things named in a list under one verb that no call was made for: "close A, B and C" with only A and C closed."""
    if any(re.search(r"\b(?:both|all|everything|every)\b", p, re.I) for p in parts(request)):
        return []
    names = [_plain(str(v)) for c in calls for v in c.arguments.values() if isinstance(v, str) and v]
    left, listing = [], False
    for part in parts(request):
        if m := verb_re.match(part):
            listing, part = True, part[m.end():]
        elif not listing or len(part.split()) > 3:
            listing = False
            continue
        item = _plain(re.sub(r"^\s*(?:up|the|my|app)\b", "", part, flags=re.I))
        if len(item) > 2 and not any(item[:5] in n or n[:5] in item for n in names if len(n) > 2):
            left.append(part.strip())
    return left
