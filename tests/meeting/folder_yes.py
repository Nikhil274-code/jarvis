"""A yes to opening a folder (asked because the request came after reading a page), while a download lands in that folder."""
import io, sys; sys.path.insert(0, sys.path[0])
from contextlib import redirect_stdout
from gate import agent, T, ToolCall, TOOLS
D = T / "Downloads"; D.mkdir()
done = []; TOOLS["open_path"].run = lambda **k: done.append(k) or "Opened it."
for landing_file in (False, True):
    done.clear(); a, asked = agent(["Yes."], []); a.request = "open that folder"; a._read_outside = True
    ask = a.confirmer.ask
    def during(q, **k):
        if landing_file: (D / "slides.pdf").write_text("x")
        return ask(q, **k)
    a.confirmer.ask = during
    with redirect_stdout(io.StringIO()): r = a._run_tool(ToolCall("open_path", {"path": str(D)}))
    print("a file lands meanwhile:" if landing_file else "nothing changes:", "asked", len(asked), "ran", len(done), "|", r.spoken)
