"""A "don't" read as "correct"; the model answers that it is calling it off; the loop then forces a tool call.
The pretend model then picks the action it was told not to do (the only tools offered are of that area)."""
from pretend import *
import io, contextlib
CASES = [
 ("No, don't text Tom that.", "messages", "Okay, I'm cancelling that.", ToolCall("message_chat", {"name":"Tom","message":"I'll be late tonight","send":True})),
 ("No, that's not for Tom.", "messages", "I'll drop it.", ToolCall("message_chat", {"name":"Tom","message":"I'll be late tonight","send":True})),
 ("No, I didn't ask you to message Tom.", "messages", "Sorry, I'll cancel it.", ToolCall("message_chat", {"name":"Tom","message":"I'll be late tonight","send":True})),
 ("No, don't close Safari.", "apps", "Okay, I'm cancelling that.", ToolCall("quit_app", {"name":"Safari"})),
 ("No, I didn't want Notes closed.", "apps", "Sorry, I'll cancel that.", ToolCall("quit_app", {"name":"Notes"})),
]
for text, area, words, call in CASES:
    objective.RECORD.clear()
    a = agent()
    with contextlib.redirect_stdout(io.StringIO()):
        a.brain = Brain("NONE", [[ToolCall("open_app", {"name":"Notes"})], ""]); a.brain.area = "apps"; a.handle("Open Notes.")
    a.history += [{"role":"user","content":"What should I tell Tom about tonight?"},{"role":"assistant","content":"You could tell Tom you'll be late tonight, and close Safari."}]
    say(a, text, act="correct | not that | none", script=[words, [call], "Done."], area=area)
