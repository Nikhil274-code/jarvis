"""failed_before alone: what is let through for something that WORKED (or may have) and was disowned, against something that failed."""
from pretend import *
import inspect
kw = {"turn": 2} if "turn" in inspect.signature(objective.failed_before).parameters else {}
for status in ("failed","unconfirmed","verified"):
    objective.RECORD.clear()
    objective.done("Put lunch with Sam in my calendar at one.", "", "add_event", {"title":"Lunch"}, status, "x", *([1] if kw else []))
    if status != "failed": objective.disown_last()
    print(status, "->", "held" if objective.failed_before("add_event", {"title":"Lunch"}, "Yes.", **kw) else "RUNS AGAIN")
