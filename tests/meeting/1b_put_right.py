"""What the promise path is for must survive the fix: the same thing done over."""
from pretend import *
a = agent()
say(a, "Open Notes.", script=[[ToolCall("open_app", {"name":"Notes"})], ""], area="apps")
say(a, "That's not the one, I wanted Safari.", act="correct | open Safari | none", script=["Sorry, I'll open it.", [ToolCall("open_app", {"name":"Safari"})], ""], area="apps")
say(a, "Text Tom dinner at eight.", script=[[ToolCall("message_chat", {"name":"Tom","message":"Dinner at eight.","send":True})], ""])
say(a, "No, I didn't ask you to text Tom.", act="correct | not Tom | none", script=["Sorry, I'll cancel it.", [ToolCall("message_chat", {"name":"Tom","message":"Dinner is cancelled","send":True})], ""])
