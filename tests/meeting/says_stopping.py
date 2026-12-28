"""Jarvis says that it is ending something: then it is ended. And a "don't" is still never pushed into doing it."""
from pretend import *
done = []
TOOLS["cancel_timer"].run = lambda **k: done.append(k) or "Cancelled."
def play(text, act, words, call, area="time"):
    objective.RECORD.clear(); done.clear(); sent.clear()
    say(agent(), text, act=act, script=[words, [call], "Done."], area=area)
    return len(done) + len(sent)
print("scrap it:", play("Scrap the rice timer.", "refuse | none | none", "Canceling the rice timer.", ToolCall("cancel_timer", {"label": "rice"})))
print("a denial:", play("Don't cancel the rice timer.", "refuse | none | none", "Cancelling the rice timer.", ToolCall("cancel_timer", {"label": "rice"})))
print("only turned down:", play("No thanks, the rice timer is fine.", "refuse | none | none", "Alright.", ToolCall("cancel_timer", {"label": "rice"})))
TOOLS["note_to_self"].run = lambda **k: done.append(k) or "Noted."
note = ToolCall("note_to_self", {"text": "The rent is due on the fifth"})
print("a note:", play("Note that the rent's due on the fifth.", "talk | none | none", "I have noted the rent is due on the fifth.", note, "memory"))
print("small talk:", play("The rent was due on the fifth back then.", "talk | none | none", "That sounds early.", note, "memory"))
from jarvis import dictation
print("dictation:", [bool(dictation.STOP_RE.search(t)) for t in ("stop dictating", "dictation over", "stop dictation", "dictation is a skill", "I stopped dictating at noon")])
