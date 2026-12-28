"""Setting up, listing and removing "when X, do Y" rules by voice (jarvis/rules.py)."""

from jarvis import rules
from jarvis.tools.registry import tool


def _add_question(a: dict) -> str:
    rule = {"kind": a["when"], "value": rules.normalize(a["when"], a["value"]), "do": a["do"].strip().rstrip(".")}
    if rules.RULE_WORDS_RE.search(rule["do"]):
        raise ValueError("A rule can't set up or remove other rules. Tell me one thing to do.")
    text = rules.describe(rule)
    return f"Add this rule: {text[0].upper() + text[1:]}?"


@tool("add_rule", "Set up an automatic rule: when something happens, Jarvis does something on its own. For "
                  "'whenever I open VS Code, play music', 'every day at 9 pm tell me what's due', 'when I plug in the "
                  "charger open WhatsApp', 'when battery drops below 20 dim the screen', 'when I join the college "
                  "wifi, start study mode'. when: app_opened, app_closed, time, charger, battery_below or "
                  "wifi_joined. value: the app name; the time ('21:00', or 'weekdays 08:00', 'weekends 10:00'); "
                  "'plugged' or 'unplugged'; the battery percent; or the Wi-Fi name. do: what to do, as the user "
                  "would say it to Jarvis ('play some music').",
      {"when": {"type": "string", "enum": list(rules.KINDS)}, "value": {"type": "string"}, "do": {"type": "string"}},
      ["when", "value", "do"], action=True, confirm=_add_question, direct=True)
def add_rule(when: str, value: str, do: str) -> str:
    rule = rules.add(when, value, do)
    text = rules.describe(rule)
    return f"Done. {text[0].upper() + text[1:]}."


@tool("list_rules", "The user's automatic rules: 'what rules do I have', 'list my automations'.", direct=True)
def list_rules() -> str:
    found = rules.load()
    if not found:
        return "You have no rules yet. Say, for example, whenever I open VS Code, play some music."
    lines = [rules.describe(r) + (" (paused)" if r.get("paused") else "") for r in found]
    lines = [line[0].upper() + line[1:] for line in lines]
    head = f"You have {len(found)} rule{'s' * (len(found) != 1)}"
    return head + ": " + "; ".join(lines) + "."


def _delete_question(a: dict) -> str:
    found = rules.find(a.get("which", ""))
    if not found:
        raise LookupError("I don't have a rule like that. Say what rules do I have to hear them.")
    if len(found) > 1:
        raise LookupError("That matches " + " and ".join(rules.describe(r) for r in found[:3]) + ". Which one?")
    return f"Delete the rule {rules.describe(found[0])}?"


@tool("delete_rule", "Remove one automatic rule: 'delete the VS Code rule', 'stop the 9 pm one'. which: words "
                     "from the rule.",
      {"which": {"type": "string"}}, ["which"], action=True, confirm=_delete_question, direct=True)
def delete_rule(which: str) -> str:
    found = rules.find(which)
    if len(found) != 1:
        raise LookupError("I couldn't tell which rule you meant, so I deleted nothing.")
    rules.remove(found[0]["id"])
    return f"Deleted the rule {rules.describe(found[0])}."
