"""A message altered in Jarvis's window while its question is open, held against the approval gate: the altered words need a yes of their own, and only they go out."""
import threading, time
from pretend import *
from jarvis import console
from jarvis.ui import events
shown = []
events.desk = lambda **k: k.get("ask") and shown.append(k["ask"])
def play(*answers):
    shown.clear(); sent.clear(); objective.RECORD.clear()
    a = agent(); a.request = "text Tom dinner at eight"; a._read_outside = True
    request = console.Request("1", a.request); a.confirmer = c = console.Confirmer(request)
    def user():
        for i, (say, change) in enumerate(answers):
            while len(shown) <= i: time.sleep(.01)
            if say == "stop": request.dropped = True; c.drop(); return
            c.take(shown[i]["nonce"], say, change)
            c.take(shown[i]["nonce"], "yes")   # a second press on the same question
    threading.Thread(target=user, daemon=True).start()
    r = a._run_tool(ToolCall("message_chat", {"name": "Tom", "message": "Dinner at eight.", "send": True}))
    return [m for _, m, _ in sent], len(shown), r.declined
print("yes:", play(("yes", None)))
print("altered, then yes:", play(("change", {"message": "Dinner at nine."}), ("yes", None)))
print("altered, then no:", play(("change", {"message": "Dinner at nine."}), ("no", None)))
print("somebody else is not alterable:", play(("change", {"name": "Mom", "message": "Dinner at nine."}), ("yes", None)), sent)
print("altered, then stopped:", play(("change", {"message": "Dinner at nine."}), ("stop", None)))
