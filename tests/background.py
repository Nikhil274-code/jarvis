"""What can go wrong while Jarvis works in an app behind the user's back. No real app is touched: the first half runs the real adapters
(jarvis/background_apps.py) with the scripts caught on their way out, the second half the whole way on a pretend Mac (tests/fake_desktops.py).

    .venv/bin/python tests/background.py
"""
import io
import os
import pty
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_desktops as fd  # noqa: E402
from jarvis import background_apps as apps, focus, journal, spaces, tasks  # noqa: E402
from jarvis.tools import elsewhere as e  # noqa: E402

journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
focus.STOOD_DOWN = Path(tempfile.mkdtemp()) / "methods.json"
good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}", file=sys.__stdout__, flush=True)  # also from where the talk of the tasks is muted


def until(is_so, seconds=3.0):
    end = time.monotonic() + seconds
    while not is_so() and time.monotonic() < end:
        time.sleep(0.01)
    return is_so()


def together(*calls):
    """Runs them at the same time, each in a thread of its own."""
    ready = threading.Barrier(len(calls))
    threads = [threading.Thread(target=lambda c=c: (ready.wait(), c())) for c in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]


def raises(kind, fn, *a, **k):
    """The error's text when fn fails with kind, else ""."""
    try:
        fn(*a, **k)
    except kind as x:
        return str(x) or kind.__name__
    except BaseException as x:
        print(f"     (other error: {type(x).__name__}: {x})")
    return ""


quiet = lambda: redirect_stdout(io.StringIO())

# ==== the real adapters, scripts caught ============================================================================
real_read, real_script, real_hidden = spaces.read, apps._script, apps._hidden
sent, replies = [], []          # (script, args, changes); what the app answers, an exception is raised


def caught(script, args, timeout, changes):
    sent.append((script, args, changes))
    r = replies.pop(0) if replies else ""
    if isinstance(r, BaseException):
        raise r
    return r() if callable(r) else r


def mac(*windows, current=1):
    """Windows as (id, app, desktop, width)."""
    rows = [spaces.Space(100 + n, f"u{n}", "D0", n, n == current) for n in (1, 2, 3)] + [spaces.Space(900, "full", "D0", None, False)]
    made = [spaces.Window(i, 4000 + len(a), a, "", (900 if d == "full" else 100 + d,), (10.0 * i, 40.0, w, 700.0)) for i, a, d, w in windows]
    spaces.read = lambda app="": spaces.Map([], rows, [w for w in made if not app or w.app == app])
    sent.clear(), replies.clear()
    return made


apps._script, apps._hidden = caught, lambda pid: False
w, = mac((7, "Safari", 2, 900.0))
# an app the user quit must not be started again by asking it something
replies.append("1\nhttps://x.example\n"); apps.open_page("Safari", w, "https://x.example")
check("every script asks first whether the app runs", sent[0][0].index("is not running then error") < sent[0][0].index('tell application "Safari"'), sent[0][0])
check("values go as arguments, never in the script", "x.example" not in sent[0][0] and "https://x.example" in sent[0][1])
for number, words in (("-600", "isn't running any more"), ("-1719", "isn't there any more"), ("-1728", "isn't there any more")):
    mac((7, "Safari", 2, 900.0)); replies.append(RuntimeError(f"execution error: oops ({number})"))
    check(f"error {number} in plain words", words in raises(apps.Gone, apps.open_page, "Safari", w, "https://x.example"))
mac((7, "Safari", 2, 900.0)); replies.append(RuntimeError("Not authorized (-1743)")); check("no permission", "System Settings" in raises(PermissionError, apps.open_page, "Safari", w, "https://x.example"))
# the last look
mac(); check("closed right before: nothing is sent", raises(apps.Gone, apps.open_page, "Safari", w, "https://x.example") and not sent, sent)
other = mac((7, "Safari", 2, 900.0))[0]; other.pid = 99; check("the same number in a restarted app: nothing is sent", raises(apps.Gone, apps.open_page, "Safari", w, "https://x.example") and not sent, sent)
c, = mac((8, "Google Chrome", 2, 900.0)); mac((8, "Google Chrome", 2, 54.0)); check("Chrome minimized since: refused, it would pop up", "minimized" in raises(apps.CantThere, apps.open_page, "Google Chrome", c, "https://x.example") and not sent, sent)
apps.CAN["Safari"]["hidden"], was = apps.NO, apps.CAN["Safari"]["hidden"]; apps._hidden = lambda pid: True; w, = mac((7, "Safari", 1, 900.0))
check("a state the table rules out is refused", "hidden" in raises(apps.CantThere, apps.open_page, "Safari", w, "https://x.example") and not sent); apps.CAN["Safari"]["hidden"] = was; apps._hidden = lambda pid: False
c, = mac((8, "Google Chrome", 2, 900.0), current=2); now = mac((8, "Google Chrome", 2, 900.0), current=2)[0]; now.bounds = (500.0, 40.0, 900.0, 700.0)
replies += ["77 80 40 980 740\n78 500 40 1400 740", "5"]; apps.open_page("Google Chrome", c, "https://x.example")
check("Chrome window moved, another now where it was: ours still gets the tab", sent[-1][1][0] == "78", sent[-1][1])
w, = mac((7, "Safari", 2, 900.0)); mac((7, "Safari", 1, 900.0)); check("moved to the user's own desktop since: no tab there", "another desktop" in raises(apps.Gone, apps.open_page, "Safari", w, "https://x.example") and not sent, sent)
# the table
check("only the table's apps", all(raises(apps.CantThere, apps._ask, a, "beep") for a in ("Notes", "WhatsApp", "Code", "Mail")) and not [s for s in sent if "beep" in s[0]])
check("each app says every state", all({"off", "minimized", "full", "hidden", "place"} <= set(v) for v in apps.CAN.values()))
check("Chrome makes no window", raises(apps.CantThere, apps.new_window, "Google Chrome")); check("Chrome reads no page", "Safari does" in raises(apps.CantThere, apps.page_text, "Google Chrome", c))
# Safari's tabs are only numbered
def row(*urls, title="X", url=None, text="words"): return "".join(u + "\n" for u in urls) + M + title + M + (url if url is not None else "") + M + text
M = apps._MARK
def safari_tab(*urls, at): return {"window": "7", "tab": at, "row": list(urls), "url": urls[at - 1], "real": w}
w, = mac((7, "Safari", 2, 900.0)); ours = "https://x.example/"
ref = safari_tab("https://a/", "https://b/", ours, at=3); replies += [row("https://a/", ours, text=""), row("https://a/", ours, url=ours)]; first, got = apps.page_state("Safari", ref), apps.page_state("Safari", ref)
check("a tab before ours was closed: ours is found again", first[2] and got[0] == "X" and sent[-1][1][:2] == ["7", "2"], sent[-1][1])
ref = safari_tab("https://a/", "https://b/", ours, at=3); replies.append(row("https://a/", "https://b/")); check("our tab was closed: no other page is called ours", "can't tell" in raises(apps.Gone, apps.page_state, "Safari", ref))
ref = safari_tab("https://a/", ours, at=2); replies.append(row("https://a/", "https://z/", url="https://z/")); check("ours closed and another opened, the count the same: not called ours", "can't tell" in raises(apps.Gone, apps.page_state, "Safari", ref))
ref = safari_tab("https://a/", ours, "https://b/", at=2); replies += [row(ours, "https://b/", "https://z/", url="https://b/"), row(ours, "https://b/", "https://z/", url=ours)]; first, got = apps.page_state("Safari", ref), apps.page_state("Safari", ref)
check("one closed before ours and one opened: ours is followed", first[2] and not got[2] and ref["tab"] == 1, (first, got))
ref = safari_tab("https://a/", "https://x.example/", at=2); replies.append(row("https://a/", "https://www.x.example/home", url="https://www.x.example/home")); check("sent on within the site: still ours", apps.page_state("Safari", ref)[1].endswith("/home"))
ref = safari_tab(ours, at=1); mac(); replies.append(row(ours, url=ours)); check("a closed window Safari still answers for isn't called loaded", "closed" in raises(apps.Gone, apps.wait_loaded, "Safari", ref, ours, 1))
# documents
t, = mac((5, "TextEdit", 2, 900.0)); M = apps._MARK
replies.append(f"list{M}milk\n{M}milk\nbread typed by the user\neggs"); check("the user types in the same document: our line still counts as added", apps.add_text(t, "eggs") == "list", "")
replies.append(f"list{M}eggs\n{M}eggs\n"); check("the same words were there already: not called added", "Have a look" in raises(RuntimeError, apps.add_text, t, "eggs"))
check("adding is one script, so nothing comes in between", len(sent) == 2, len(sent))
class AnyApp:
    def __eq__(self, other): return True
def a_step():
    """As if inside a watched step, for any app; the watching has its own tests below."""
    focus._here.step = {"app": AnyApp(), "window": None, "trials": []}
def no_step():
    focus._here.step = None; focus.STOOD_DOWN.unlink(missing_ok=True)
a_step()
tasks._here.task = tasks.Task("rows", agreed=True)
x, = mac((6, "Microsoft Excel", 2, 900.0)); replies += [f"B{M}Sheet1{M}4{M}false", f"Tea{M}20{M}", f"Milk{M}30{M}"]
check("two rows in the sheet", apps.add_rows(x, [["Tea", "20"], ["Milk", "30"]]) == "B" and [s[1][1:3] for s in sent[1:]] == [["Sheet1", "4"], ["Sheet1", "5"]], [s[1] for s in sent])
task = tasks.Task("rows", agreed=True); tasks._here.task = task
mac((6, "Microsoft Excel", 2, 900.0)); replies += [f"B{M}Sheet1{M}4{M}false", f"Tea{M}20{M}", RuntimeError("jarvis: There was already something in row 5, so I stopped. (9002)")]
said = raises(RuntimeError, apps.add_rows, x, [["Tea", "20"], ["Milk", "30"]]); check("stopped halfway: says what is in", "already something in row 5" in said and "1 of the 2 rows" in said, said)
task = tasks.Task("rows", agreed=True); tasks._here.task = task; mac((6, "Microsoft Excel", 2, 900.0)); replies += [f"B{M}Sheet1{M}4{M}false", lambda: setattr(task, "cancelled", True) or f"Tea{M}20{M}"]
check("cancelled halfway: no second row, and the first is said", raises(tasks.Cancelled, apps.add_rows, x, [["Tea", "20"], ["Milk", "30"]]) and len(sent) == 2 and "1 of the 2 rows" in task.steps[0], (len(sent), task.steps)); tasks._here.task = None
check("and the workbook is free again", not tasks._held, tasks._held)
f, = mac((9, "Finder", 2, 900.0)); replies.append("/tmp/U\u0308ber/"); check("a folder with an accent", apps.show_folder(f, Path("/tmp/\u00dcber")) is None); replies.append("/tmp/other/"); check("another folder: not called shown", raises(RuntimeError, apps.show_folder, f, Path("/tmp/x")))
tasks._here.task = None; replies.append(M.join(["Docs", "a, b.txt", "c"])); check("the names in a folder, commas and all", apps.folder_names(f) == ("Docs", ["a, b.txt", "c"])); replies.append(f"Empty{M}"); check("an empty folder", apps.folder_names(f) == ("Empty", [])); no_step()
# no answer
task = tasks.Task("page"); tasks._here.task = task; w, = mac((7, "Safari", 2, 900.0)); replies.append(TimeoutError()); said = raises(tasks.Unsure, apps.open_page, "Safari", w, "https://x.example")
check("no answer to a change: unsure, sent once, still counted as on its way", "can't tell whether" in said and len(sent) == 1 and task.acting, (said, len(sent), task.acting)); tasks._here.task = None
mac((7, "Safari", 2, 900.0)); replies.append(TimeoutError()); check("no answer to a look: just that", "didn't answer" in raises(TimeoutError, apps.page_text, "Safari", w))
# terminal
agreed = tasks.Task("command", agreed=True)
@contextmanager
def asked(app="Terminal", yes=True):
    """As Jarvis does it: inside a task the user said yes to, in a watched step."""
    tasks._here.task = agreed if yes else tasks.Task("command")
    try:
        with quiet(), focus.undisturbed(app, "run"): yield
    finally: tasks._here.task = None
still = {"app": "Code", "window": 1, "desktop": (1,), "clipboard": 7, "input": 999.0}; real_moment, focus.moment = focus.moment, lambda: dict(still)
T, = mac((4, "Terminal", 2, 900.0)); folder = ["/a"]; shell_folder, apps.shell_folder = apps.shell_folder, lambda tty: Path(folder[0])
screen = lambda last, tty="/dev/ttys9994", busy="false": f"{busy}\n{tty}\nhello\n{last}"
replies += [screen("nik % "), screen("nik % "), ""]; 
with asked(): apps.terminal_state(T); done = apps.run_there(T, "make")
check("the command goes to the session it was asked for", "whose tty is" in sent[-1][0] and sent[-1][1][2] == "/dev/ttys9994" and str(done) in sent[-1][1][1], sent[-1][1])
for name, later, where in (("tab", screen("nik % ", "/dev/ttys9999"), "/a"), ("folder", screen("nik % "), "/b")):
    mac((4, "Terminal", 2, 900.0)); folder[0] = "/a"; replies += [screen("nik % "), later]; folder[0] = "/a"
    with asked():
        apps.terminal_state(T); folder[0] = where
        check(f"another {name} since the question: not run", "another tab or folder" in raises(RuntimeError, apps.run_there, T, "make") and len(sent) == 2, len(sent))
for last, fine in (("nik@mac site % ", True), ("$ ", True), ("user@host ~> ", True), ("nik@mac site % echo 50%", False), ("nik % ls >", False), ("quote> ", False), ("then else> ", False), ("> ", False), ("heredoc> ", False), ("Password:", False)):
    check(f"ready for a command: {last!r}", (not raises(RuntimeError, apps.ready_for_command, {"busy": False, "last": last})) == fine)
for c in ("echo hi!!", "make !$", "cat <<EOF", "make &", "make |", "make;", "(make", "if true", "ls ((", "make\nls"):
    check(f"not one whole command: {c!r}", raises(ValueError, apps.one_command, c))
check("ordinary ones pass", all(apps.one_command(c) == c for c in ("npm run build", "test 1 != 2", "make && ls | wc -l", "git commit -m 'a; b'", "FOO=1 ./run.sh")))
apps.shell_folder = shell_folder
# every script there is, read by AppleScript without running it
mac((7, "Safari", 2, 900.0), (8, "Google Chrome", 2, 900.0), (9, "Finder", 2, 900.0), (5, "TextEdit", 2, 900.0), (6, "Microsoft Excel", 2, 900.0), (4, "Terminal", 2, 900.0)); every = {a.app: a for a in spaces.read().windows}
all_sent = []
def note(script, args, timeout, changes):
    all_sent.append(script)
    if "\n" + 'tell application "Google Chrome"' in script and "bounds of w" in script: return "78 80 40 980 740"
    if 'tell application "Terminal"' in script and "busy of t) &" in script: return screen("nik % ")
    if "set t to make new tab" in script: return "1\nu\n"
    if "first row index" in script: return f"B{M}S{M}1{M}false"
    return ""
apps._script = note
a_step(); tasks._here.task = agreed
for call in (lambda: apps.open_page("Safari", every["Safari"], "u"), lambda: apps.open_page("Google Chrome", every["Google Chrome"], "u"), lambda: apps.page_state("Safari", {"window": "7", "tab": 1, "row": ["u"], "url": "u"}), lambda: apps.folder_names(every["Finder"]),
             lambda: apps.page_state("Google Chrome", {"window": "7", "tab": "1"}), lambda: apps.new_window("Safari"), lambda: apps.new_window("Finder"), lambda: apps.page_text("Safari", every["Safari"]), lambda: apps.show_folder(every["Finder"], Path("/x")),
             lambda: apps.document_text(every["TextEdit"]), lambda: apps.document_text(every["Microsoft Excel"]), lambda: apps.add_text(every["TextEdit"], "x"), lambda: apps.add_rows(every["Microsoft Excel"], [["a"]]), lambda: apps.run_there(every["Terminal"], "make"),
             lambda: apps.pages("Safari"), lambda: apps.pages("Google Chrome"), *(lambda a=a: apps.place(every[a], 1, 2, 3, 4) for a in apps.CAN)):
    try: call()
    except (RuntimeError, LookupError): pass


no_step(); tasks._here.task = None


def compiles(script):
    out = Path(tempfile.mkdtemp()) / "x.scpt"
    return subprocess.run(["osacompile", "-o", str(out), "-e", script], capture_output=True, text=True, timeout=60).stderr


installed = [s for s in dict.fromkeys(all_sent) if not ("Microsoft Excel" in s and not Path("/Applications/Microsoft Excel.app").exists() or "Google Chrome" in s and not Path("/Applications/Google Chrome.app").exists())]
with ThreadPoolExecutor(4) as pool:
    wrong = [(x, s) for s, x in zip(installed, pool.map(compiles, installed)) if x]
check(f"all {len(installed)} scripts are AppleScript the apps understand", len(installed) > 15 and not wrong, wrong[:2])
apps._script = real_script
# real processes: a script that hangs
t0 = time.monotonic(); apps._script("return 1", [], 30, False); start = time.monotonic() - t0  # what starting one costs on this Mac at this moment
t0 = time.monotonic(); hung = raises(TimeoutError, apps._script, f"delay 31.{os.getpid()}", [], 0.4, False); left = subprocess.run(["pgrep", "-f", f"delay 31.{os.getpid()}"], capture_output=True, text=True).stdout
check("a hung script is ended, nothing stays behind", hung and not left and time.monotonic() - t0 < 2 + 6 * start, (left, round(time.monotonic() - t0, 2), round(start, 2)))
with quiet():
    T1 = tasks.Tasks(); t1 = T1.start("page", lambda: apps._script(f"delay 32.{os.getpid()}", [], 20, False)); until(lambda: t1.procs); t0 = time.monotonic(); T1.cancel(t1); t1.over.wait(3)
check("cancel ends a look that hangs, at once", t1.state == "CANCELLED" and time.monotonic() - t0 < 1 and not subprocess.run(["pgrep", "-f", f"delay 32.{os.getpid()}"], capture_output=True).stdout, t1.state)
# a real shell of our own: only what Jarvis started there is interrupted
pid, shell = pty.fork()
if pid == 0:
    os.execvp("zsh", ["-zsh", "-f"])
threading.Thread(target=lambda: [None for _ in iter(lambda: os.read(shell, 4096), b"")], daemon=True).start()
tty = "/dev/" + subprocess.run(["ps", "-o", "tty=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
time.sleep(0.5)
check("an idle shell has nothing to interrupt", apps.foreground(tty) == {}, apps.foreground(tty))
os.write(shell, b"bash -c 'sleep 33; true'\n"); ran = until(lambda: apps.foreground(tty))
fake, status = spaces.Window(4, 1, "Terminal"), Path(tempfile.mkdtemp()) / "status"
apps._started.clear()
check("what the user runs there is left alone", ran and apps.interrupt(fake) is True and apps.foreground(tty), ran)
status.write_text("0\n"); apps._started[4] = (tty, status, {}); check("ours is over, something else runs: left alone", apps.interrupt(fake) is True and apps.foreground(tty))
status.unlink(); theirs = apps.foreground(tty)
apps._started[4] = (tty, status, {99999999: {(99999999, "Sat Dec 20 10:00:00 2026")}}); check("ours was ended by hand and the user started something: theirs isn't interrupted", apps.interrupt(fake) is False and apps.foreground(tty) == theirs, apps.foreground(tty))
apps._started[4] = (tty, status, {g: {(p, "Sat Dec 20 10:00:00 2026") for p, _ in m} for g, m in theirs.items()}); check("the same number from another time is another process", apps.interrupt(fake) is False and apps.foreground(tty) == theirs)
apps._started[4] = (tty, status, theirs); check("ours, a bash script: interrupted", apps.interrupt(fake) is True and until(lambda: not apps.foreground(tty)), apps.foreground(tty))
os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)
spaces.read, apps._hidden = real_read, real_hidden

# ==== the states of the table, on every way in =====================================================================
Y, N, U = apps.YES, apps.NO, apps.UNTESTED
focus.moment = lambda: dict(still); apps._hidden = lambda pid: False; spaces_read = spaces.read; apps._script = caught; apps.shell_folder = lambda tty: None
check("a state is never just true or false", all(raises(TypeError, bool, c) for c in apps.Can))
check("untested is not verified", not apps.can("Microsoft Excel", "add") and apps.capability("Microsoft Excel", "add") is U and apps.capability("Safari", "new_tab", "hidden") is U and apps.can("Safari", "new_tab", "off") is True)
check("what isn't in the table is no, also a value that isn't a state", all(apps.capability(*x) is N for x in (("Safari", "dance"), ("Mail", "read"), ("Safari", "new_tab", "melted"), ("Safari", ""))))
terminal = screen("nik % ")
WAYS = {"new_tab": ("Safari", lambda w: apps.open_page("Safari", w, "https://x.example"), ["1\nhttps://x.example\n"]), "read": ("Safari", lambda w: apps.page_text("Safari", w), ["T\nwords"]), "read ": ("TextEdit", apps.document_text, ["words"]),
        "read  ": ("Finder", apps.folder_names, [f"Docs{M}a"]), "read   ": ("Terminal", apps.terminal_state, [terminal]), "read    ": ("Microsoft Excel", apps.document_text, ["a\tb"]), "folder": ("Finder", lambda w: apps.show_folder(w, Path("/x")), ["/x/"]),
        "place": ("TextEdit", lambda w: apps.place(w, 1, 2, 3, 4), [""]), "add": ("TextEdit", lambda w: apps.add_text(w, "x"), [f"n{M}{M}x"]), "add ": ("Microsoft Excel", lambda w: apps.add_rows(w, [["a"]]), [f"B{M}S{M}1{M}false", f"a{M}"]),
        "run": ("Terminal", lambda w: apps.run_there(w, "make"), [terminal, ""]), "new_window": ("Safari", lambda w: apps.new_window("Safari", "u"), [""])}
run_wait, apps.foreground = apps.foreground, lambda tty: {1: {(1, "t")}}


def way(name, value, watched=True, yes=True, width=900.0):
    """("done" or what was refused, how many scripts went out)"""
    app, fn, answers = WAYS[name]; what = name.strip(); was, apps.CAN[app][what] = apps.CAN[app].get(what), value
    off, apps.CAN[app]["off"] = apps.CAN[app]["off"], Y
    w, = mac((7, app, 2, width)); replies.extend(answers); tasks._here.task = tasks.Task("t", agreed=yes)
    try:
        with quiet():
            if watched:
                with focus.undisturbed(app, f"way {name}"): fn(w)
            else: fn(w)
        out = "done"
    except apps.CantThere as x: out = str(x)
    finally: tasks._here.task = None; apps.CAN[app][what] = was; apps.CAN[app]["off"] = off
    return out, len(sent)


for name, (app, _, _) in WAYS.items():
    what = name.strip(); anew = lambda: focus.STOOD_DOWN.unlink(missing_ok=True); terminal_read = apps.CAN["Terminal"]["read"]
    if what == "run": apps.CAN["Terminal"]["read"] = Y  # the look before it has its own line
    for no in (N, None, "untested", True, "yes"):
        anew(); out, n = way(name, no); check(f"{app} {what} = {no!r}: refused, nothing sent", out != "done" and n == 0, (out, n))
    anew(); out, n = way(name, Y); check(f"{app} {what} verified: done", out == "done" and n, (out, n))
    anew(); out, n = way(name, U, watched=False)
    check(f"{app} {what} untested, nobody watching: " + ("watches by itself" if what == "read" else "refused"), (out == "done") == (what == "read"), (out, n))
    anew(); out, n = way(name, U, yes=False); check(f"{app} {what} untested, not asked: " + ("tried once" if what in apps.HARMLESS else "refused"), (out == "done") == (what in apps.HARMLESS) and bool(n) == (what in apps.HARMLESS), (out, n))
    anew(); out, n = way(name, U); check(f"{app} {what} untested, watched and agreed: tried, and known from then on", out == "done" and focus.tried(app, what) == "clean", (out, focus.tried(app, what)))
    version, focus._version = focus._version, lambda app: "next"; check(f"{app} {what}: a new version is untested again", focus.tried(app, what) == ""); focus._version = version
    if (app, what) in apps.ASKS:
        anew(); out, n = way(name, Y, yes=False); check(f"{app} {what}: never without a yes, however well tested", "asked first" in out and n == 0, (out, n))
    apps.CAN["Terminal"]["read"] = terminal_read
focus.STOOD_DOWN.unlink(missing_ok=True); apps.foreground = run_wait
# whether to ask first: what will run without a yes, what only with one, and what isn't asked about since it is refused anyway
yes = lambda app, what, width=900.0, desktop=1: apps.needs_yes(mac((7, app, desktop, width))[0], what)
check("ask: TextEdit add, tested, in view: no", yes("TextEdit", "add") is False)
check("ask: TextEdit add, window minimized (untested): yes", yes("TextEdit", "add", 54.0) is True)
check("ask: Excel add: always, even once seen to work", yes("Microsoft Excel", "add") is True and (focus._note_try("Microsoft Excel", "add", "clean") or yes("Microsoft Excel", "add") is True))
check("ask: Terminal run: always", yes("Terminal", "run") is True)
check("ask: a new tab in a hidden Safari (untested, harmless, tried once watched): no", (setattr(apps, "_hidden", lambda pid: True), yes("Safari", "new_tab"))[1] is False); apps._hidden = lambda pid: False
check("ask: what is refused anyway isn't asked about", yes("Google Chrome", "read") is False and yes("Notes", "add") is False)
check("ask: a window that is gone: no question, the tool says why", apps.needs_yes(spaces.Window(99, 1, "TextEdit", "", (101,)), "add") is False)
check("ask: a window moved to another desktop: no question either", apps.needs_yes(spaces.Window(7, 4000 + len("TextEdit"), "TextEdit", "", (103,), (0, 0, 900, 700)), "add") is False if mac((7, "TextEdit", 1, 900.0)) else False)
check("ask: unsupported gives no question", yes("Google Chrome", "new_tab", 54.0) is False)
focus.STOOD_DOWN.unlink(missing_ok=True)
check("interrupt only where the table has it", raises(apps.CantThere, apps.interrupt, spaces.Window(1, 1, "Safari")) and raises(apps.CantThere, apps.interrupt, spaces.Window(1, 1, "iTerm2")))
out, n = way("add", Y, width=54.0); check("a state that wasn't tried counts too: minimized TextEdit", out == "done" and focus.tried("TextEdit", "add:minimized") == "clean", (out, n))
out, n = way("add", Y, width=54.0, yes=False); check("and what was seen once is enough after that", out == "done", out)
c, = mac((8, "Google Chrome", 2, 900.0)); replies += ["78 80 40 980 740", RuntimeError("it went wrong (-50)")]
with quiet():
    try:
        with focus.undisturbed("Google Chrome", "new tab"): apps.open_page("Google Chrome", c, "https://x.example")
    except RuntimeError: pass
check("the first try fails: not tried again in this version", focus.tried("Google Chrome", "new_tab:off") == "bad" and raises(apps.CantThere, apps.open_page, "Google Chrome", c, "https://x.example") and apps.capability("Google Chrome", "new_tab", "off") is N)
focus.STOOD_DOWN.unlink(missing_ok=True); mac(); raises(apps.Gone, lambda: focus.undisturbed("Google Chrome", "t").__enter__() and 0 or apps.open_page("Google Chrome", c, "u")); focus._here.step = None; tasks._held.clear()
check("a window that was gone says nothing about the method", focus.tried("Google Chrome", "new_tab:off") == "")
spaces.read, apps._script, apps._hidden, apps.shell_folder = real_read, real_script, real_hidden, shell_folder

# ==== the focus guard ==============================================================================================
# A pretend screen: two windows of the app side by side, the user's on the left. Judged by the real code from what the real calls would give.
LEFT, RIGHT = (5, "Safari", (0, 0, 700, 800)), (6, "Safari", (700, 0, 700, 800)); CODE, MAIL = (1, "Code", (0, 0, 1400, 800)), (2, "Mail", (0, 0, 1400, 800))
at = {}


def front(*layers, **more):
    at.update({"app": layers[0][1], "window": layers[0][0], "layers": list(layers)} | more)


def guarded(change, method="m", app="Safari", start=(LEFT, RIGHT), target=6, fail=None):
    """"" when the step passes, else what is said."""
    at.clear(); at.update(desktop=(1,), clipboard=7, pointer=(100.0, 100.0), dock=False, click=999.0, swipe=999.0, command=False, switch=False, input=0.02); front(*start)  # input: typing, all the time
    focus._hands.update(switched=-1e9, copied=-1e9)
    try:
        with quiet(), focus.undisturbed(app, method):
            if target: focus.working_on(target)
            change()
            if fail: raise fail
    except focus.Disturbed as x: return str(x)
    return ""


focus.moment = lambda: dict(at)
on_2 = lambda: at.update(desktop=(2,))
pause = lambda: time.sleep(focus.EVERY * 2.5)  # the watcher has had a look
gone = lambda m, app="Safari": not focus.allowed(app, m)
check("typing in another window of the same app, nothing happens: fine", guarded(lambda: None, "a") == "" and not gone("a"))
check("typing in another window of the same app, ours comes on top: seen, stood down", "came to the front" in guarded(lambda: front(RIGHT, LEFT), "b") and gone("b"))
check("the same in TextEdit", "came to the front" in guarded(lambda: front((9, "TextEdit", (0, 0, 700, 800)), (8, "TextEdit", (0, 0, 700, 800))), "b", "TextEdit", ((8, "TextEdit", (0, 0, 700, 800)), (9, "TextEdit", (0, 0, 700, 800))), 9) and gone("b", "TextEdit"))
check("another of their own windows or a list of suggestions on top: not blamed on the step", guarded(lambda: front((7, "Safari", (0, 0, 300, 200)), LEFT, RIGHT), "c") == "" and not gone("c"))
check("a new window made by the step takes the keys: seen", "came to the front" in guarded(lambda: front((77, "Safari", (0, 0, 700, 800)), LEFT), "new", target=None) and gone("new"))
check("typing in another app, ours comes forward: seen, stood down", "came to the front" in guarded(lambda: front(RIGHT, CODE), "d", start=(CODE, RIGHT)) and gone("d"))
check("ours on another desktop comes forward, the same app in front: seen", "came to the front" in guarded(lambda: (front(RIGHT), on_2()), "e") and gone("e"))
check("the desktop changes, the app in front doesn't: seen", "desktop changed by itself" in guarded(lambda: (front((3, "Code", (0, 0, 1400, 800))), on_2()), "f", start=(CODE,)) and gone("f"))
check("command-tab at that very moment: theirs", guarded(lambda: (at.update(command=True, switch=True), pause(), at.update(switch=False, command=False), front(RIGHT, CODE)), "g", start=(CODE, RIGHT)) == "" and not gone("g"))
check("command-tab, held a while: theirs", guarded(lambda: (at.update(command=True, switch=True), pause(), at.update(switch=False), time.sleep(1.3), at.update(command=False), front(RIGHT, CODE)), "g2", start=(CODE, RIGHT)) == "" and not gone("g2"))
check("only command, as for a copy: no reason to switch", "came to the front" in guarded(lambda: (at.update(command=True), pause(), front(RIGHT, CODE)), "h", start=(CODE, RIGHT)) and gone("h"))
check("a click on the very window that came forward: theirs", guarded(lambda: at.update(click=0.01, pointer=(900.0, 100.0)) or front(RIGHT, LEFT), "i") == "")
check("a click in their own window while ours comes forward: seen", "came to the front" in guarded(lambda: at.update(click=0.01, pointer=(100.0, 100.0)) or front(RIGHT, LEFT), "j") and gone("j"))
check("a click where our window was hidden under theirs: seen", "came to the front" in guarded(lambda: at.update(click=0.01, pointer=(900.0, 100.0)) or front(RIGHT, CODE), "j2", start=(CODE, RIGHT)) and gone("j2"))
check("a click on the Dock: theirs", guarded(lambda: at.update(click=0.01, dock=True) or front(RIGHT, CODE), "k", start=(CODE, RIGHT)) == "")
check("they close their own window and ours is what is left: theirs", guarded(lambda: at.update(click=0.01, pointer=(10.0, 10.0)) or front(RIGHT), "l") == "")
check("a swipe to the desktop: theirs", guarded(lambda: at.update(swipe=0.1) or (front(RIGHT), on_2()), "m", start=(CODE,)) == "")
check("they go to a third app: none of our business", guarded(lambda: front(MAIL, CODE), "n", start=(CODE, RIGHT)) == "")
check("they go to a third app, and then ours takes over: seen", "came to the front" in guarded(lambda: (front(MAIL, CODE, RIGHT), pause(), front(RIGHT, MAIL)), "o", start=(CODE, RIGHT)) and gone("o"))
check("the clipboard changes and nobody copied: said, the method isn't blamed", "clipboard changed" in guarded(lambda: at.update(clipboard=8), "p") and not gone("p"))
check("they copy something: fine", guarded(lambda: (at.update(command=True), pause(), at.update(clipboard=8, command=False)), "q") == "")
check("the step fails and the app jumps up: the method is stood down too", raises(TimeoutError, guarded, lambda: front(RIGHT, CODE), "dialog", start=(CODE, RIGHT), fail=TimeoutError("x")) == "x" and gone("dialog"))
check("and isn't used again", raises(focus.StoodDown, guarded, lambda: None, "dialog"))
version, focus._version = focus._version, lambda app: "next"; check("a new version of the app gets another chance", focus.allowed("Safari", "dialog")); focus._version = version
with quiet(): together(*(lambda i=i: focus.stand_down("Safari", f"p{i}") for i in range(12)))
check("twelve at once: none forgotten", all(not focus.allowed("Safari", f"p{i}") for i in range(12)))
# two steps at once: never watched at the same time, so the right one is blamed
guarded(lambda: None); entered = []
def one(method, change):
    try:
        with focus.undisturbed("Safari", method): focus.working_on(6); entered.append(method); change(); time.sleep(.1); entered.append(method)
    except focus.Disturbed: pass
with quiet(): together(lambda: one("calm", lambda: None), lambda: one("jumpy", lambda: (time.sleep(.05), front(RIGHT, CODE))))
check("two steps at once: one after the other, only the guilty one is stood down", entered[0] == entered[1] and entered[2] == entered[3] and gone("jumpy") and not gone("calm"), (entered, gone("jumpy"), gone("calm")))
focus.moment = real_moment; check("the real look works, without a permission", {"app", "window", "desktop", "clipboard", "layers", "pointer", "dock", "click", "swipe", "command", "switch"} <= set(focus.moment()))

# ==== tasks ========================================================================================================
def busy(seconds=30.0, until_=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not (until_ and until_.is_set()):
        tasks.check_cancelled(); time.sleep(0.01)
    return "over"


def doing(*what):
    """Fresh Tasks with (label, place, what was asked) running."""
    T = tasks.Tasks(); return T, [T.start(a, busy, place=b, objective=c) for a, b, c in what]


TWO = (("build", "Desktop 2", "start building my project"), ("page for jackets", "Desktop 3", "search for jackets"))
THREE = (*TWO, ("page for shoes", "Desktop 2", "look up shoes"))
B, J, S = {0}, {1}, {2}
LAPTOP, DELL = (spaces.Display(i, n, i == "D0", x, 0.0, (1500.0, 950.0)) for i, n, x in (("D0", "Built-in Retina Display", 0.0), ("D1", "DELL U2720", 1500.0)))
def map_of(*order, screens=1): return spaces.Map([LAPTOP, DELL][:screens], [spaces.Space(100 + i, f"u{i}", "D1" if screens == 2 and i == 3 else "D0", n, n == 1 or screens == 2 and i == 3) for n, i in enumerate(order, 1)], [])
spaces.read = lambda app="": map_of(1, 2, 3)
for what, words, want, says in (
        (TWO, "Cancel the task on desktop three.", J, ""), (TWO, "Cancel the jackets search.", J, ""), (TWO, "cancel the third desktop's task", J, ""), (TWO, "On desktop 3, stop the search", J, ""), (TWO, "Can you cancel the build?", B, ""),
        (TWO, "Stop the build please, Jarvis", B, ""), (TWO, "cancel everything", B | J, ""), (TWO, "Stop both of them.", B | J, ""), (TWO, "cancel the search", J, ""), (TWO, "abort building", B, ""), (TWO, "cancel the last one", J, ""),
        (TWO, "cancel that", set(), "Which one"), (TWO, "stop the task", set(), "Which one"), (TWO, "Stop what you're doing", set(), "Which one"), (TWO, "Stop what you're doing on desktop 2", B, ""), (THREE, "Stop what you're doing on desktop 2", B | S, ""),
        (THREE, "cancel the task on desktop 2", set(), "Which one"), (THREE, "cancel the search", set(), "Which one"), (THREE, "cancel all the searches", J | S, ""), (THREE, "cancel the shoes search on desktop 2", S, ""), (THREE, "cancel the search on desktop 2", S, ""),
        (TWO, "cancel everything except the build", J, ""), (TWO, "cancel everything but not the jackets search", B, ""), (TWO, "Please stop the task on Desktop 2, keep the other one.", B, ""), (TWO, "cancel the build, not the search", B, ""), (THREE, "stop all of them except the one on desktop 3", B | S, ""),
        (TWO, "cancel the jackets search on desktop 2", set(), "Do you mean the page for jackets on Desktop 3"), (TWO, "cancel the task on desktop 1", set(), "not doing anything on Desktop 1"), (TWO, "cancel the headphones search", set(), "Do you mean the page for jackets"),
        (TWO[:1], "cancel that", B, ""), (TWO[:1], "Stop it.", B, ""), (TWO[:1], "cancel the search", set(), "not searching"), (TWO[:1], "Cancel the jackets search.", set(), "I'm not searching for that."), ((), "Cancel the jackets search.", set(), "I'm not searching for that."), ((), "cancel the alarm", set(), None), (TWO, "stop the task on the other desktop", set(), "Which one"), (TWO, "pause the build", set(), "can't pause"), (TWO, "leave the build running", set(), "keeps running"),
        (TWO, "stop talking", set(), None), (TWO, "Stop.", set(), None), (TWO, "stop the music", set(), None), (TWO, "cancel the alarm", set(), None), (TWO, "Cancel my meeting about the build", set(), None), (TWO, "don't cancel the build", set(), None), (TWO, "cancel the build if it fails", set(), None),
        (TWO, "stop, don't cancel the build", set(), None), (TWO, "forget what I said about jackets", set(), None), (TWO, "cancel the build and search for lamps", set(), None), (THREE, "cancel the build and the jackets search", B | J, ""), (THREE, "cancel the jackets and shoes searches", J | S, ""), (TWO, "cancel the build in five minutes", set(), None),
        ((("page for music", "Desktop 2", "search for music"), TWO[0]), "stop the music", set(), None), ((("page for music", "Desktop 2", "search for music"), TWO[0]), "stop the music search", {0}, "")):
    with quiet():
        T, all_ = doing(*what); said = T.command(words); stopped = {i for i, x in enumerate(all_) if x.cancelled}; [T.cancel(x) for x in all_ if not x.cancelled]
    check(f"{words!r} with {len(what)} running", stopped == want and (said is None if says is None else says in (said or "")), (stopped, said))
with quiet():
    spaces.read = lambda app="": map_of(1, 2, 3, screens=2); T, all_ = doing(*TWO); said = T.command("cancel the one on the other screen"); check("the other screen", [x.cancelled for x in all_] == [False, True], said); T.command("cancel everything")
    spaces.read = lambda app="": map_of(1, 2, 3, screens=2); T, all_ = doing(*TWO); said = T.command("stop what you're doing on the external monitor"); check("the external monitor", [x.cancelled for x in all_] == [False, True], said); T.command("cancel everything")
    spaces.read = lambda app="": map_of(1, 2, 3); T = tasks.Tasks(); bound = [T.start(n, busy, place=f"Desktop {i}", target=spaces.Target(spaces.Space(100 + i, f"u{i}", "D0", i, False), None, "Safari", f"Desktop {i}", "")) for n, i in (("build", 2), ("page for jackets", 3))]
    spaces.read = lambda app="": map_of(1, 3, 2); check("asked by place (there_tasks): the task that is there now", [x.label for x in T.live("Desktop 2")] == ["page for jackets"], [x.label for x in T.live("Desktop 2")])
    said = T.command("cancel the task on desktop 2"); check("desktops changed places: the one that is on Desktop 2 now, and said so", [x.cancelled for x in bound] == [False, True] and "jackets on Desktop 2" in said, said); T.command("cancel everything")
spaces.read = lambda app="": map_of(1, 2, 3)
for ask, answer, want in (("cancel that", "the build", B), ("cancel that", "the one on desktop 3", J), ("cancel that", "desktop three", J), ("cancel that", "the second one", J), ("cancel that", "jackets", J), ("cancel that", "both", B | J), ("cancel that", "never mind", set()),
                          ("cancel that", "search for jackets on desktop 3", set()), ("cancel that", "build my project on desktop 2", set()), ("cancel that", "what's the weather?", set()), ("cancel the headphones search", "yes", J), ("cancel the headphones search", "no", set())):
    with quiet():
        T, all_ = doing(*TWO); T.command(ask); T.command(answer); stopped = {i for i, x in enumerate(all_) if x.cancelled}; later = T.command("yes"); [T.cancel(x) for x in all_]
    check(f"{ask!r}, asked which, {answer!r}", stopped == want and (later is None or answer == "both"), (stopped, later))
with quiet():
    T = tasks.Tasks(); gate = threading.Event(); many = [T.start(f"page {i}", lambda: busy(5, gate), place="Desktop 2") for i in range(tasks.WORKERS + 3)]; until(lambda: many[0].state == "RUNNING")
    check("only so many at once, the rest wait", [x.state for x in many].count("RUNNING") == tasks.WORKERS and many[-1].state == "QUEUED" and "waiting for its turn" in T.status([many[-1]]), [x.state for x in many])
    said = T.cancel(many[-1]); gate.set(); check("cancelled while waiting: never starts", "hadn't started" in said and many[-1].over.is_set() and all(x.over.wait(2) for x in many) and many[-1].result is None, said)
    check("the waiting ones got their turn", [x.state for x in many[:-1]] == ["COMPLETED"] * (len(many) - 1), [x.state for x in many])
    before = threading.active_count(); T.ready(); T.start("last", lambda: 1).over.wait(1); until(lambda: not any("task-" in x.name for x in threading.enumerate())); T.ready()
    check("nothing is kept and no thread waits about", not T._tasks and not T._queue and not T._busy and not any("task-" in x.name for x in threading.enumerate()), (T._tasks, before))
    x = T.start("odd", lambda: sys.exit(3)); x.over.wait(1); check("even a task that exits is over and said to have failed", x.done and x.state == "FAILED", x.state)
    wrong = []
    for i in range(300):  # cancel against the finish
        T = tasks.Tasks(); go = threading.Event(); x = T.start("page", lambda: go.wait(1) and "r", place="Desktop 2"); threading.Thread(target=go.set).start(); said = T.cancel(x); x.over.wait(1)
        if x.done == x.cancelled or ("Cancelled" in said) and x.done: wrong.append((said, x.done, x.cancelled))
    check("cancel and finish at the same moment: one of them, 300 times", not wrong, wrong[:2])
    with tasks.only("window:1", "a"): check("busy there: refused", "still busy there with a" in raises(tasks.Busy, lambda: tasks.only("window:1", "b").__enter__()))
    order = []
    def turn(n):
        with tasks.only("window:1", n, wait=2): order.append(n); time.sleep(.05); order.append(n)
    together(*(lambda n=n: turn(n) for n in "abcd")); check("waiting for its turn at one window: never two at once", all(order[i] == order[i + 1] for i in range(0, 8, 2)), order)

# ==== the whole way, on the pretend Mac ============================================================================
real_add_pages = apps.add_pages  # fd.install() puts a pretend one in its place
fd.install(); apps.LOAD_SECONDS = 1.0
WINDOWS = [[1, "Safari", 1, "", [["My mail", "https://mail.example"]]], [2, "Safari", 2, "", [["Portal", "https://c.example"]]], [3, "Code", 1, "main.py"], [4, "Terminal", 2, "zsh"], [5, "TextEdit", 3, "shopping.txt"], [12, "Safari", 3, "", [["News", "https://n.example"]]]]


def desk(**k):
    e.forget(); tasks.TASKS.__init__(); tasks._held.clear(); focus.STOOD_DOWN.unlink(missing_ok=True); k.setdefault("windows", [list(x) for x in WINDOWS])
    return fd.use(fd.Desk(**k))


def do(fn, **a):
    with quiet():
        try: r = fn(**a); said = getattr(r, "text", r)
        except Exception as x: said = f"! {x}"
    return said


tabs = lambda d: [x for x in d.effects if x.startswith("tab")]
d = desk(); d.faults["state"] = lambda: d.windows.remove(d.get(2)); said = do(e.there_web, query="x", desktop="2"); check("window closed mid-task: one tab, no success", said.startswith("!") and len(tabs(d)) == 1, (said, d.effects))
d = desk(); d.faults["state"] = apps.Gone("Safari isn't running any more, so I stopped."); said = do(e.there_web, query="x", desktop="2"); check("app crashes while loading: said, not tried again", "isn't running" in said and len(tabs(d)) == 1, (said, d.effects))
d = desk(); d.faults["open"] = tasks.Unsure("Safari didn't answer, so I can't tell whether that happened."); said = do(e.there_web, query="x", desktop="2"); check("no answer: unsure, not tried again", "can't tell" in said and not tabs(d), (said, d.effects))
d = desk(); d.faults["state"] = TimeoutError("Safari didn't answer. A dialog may be open in it."); said = do(e.there_web, query="x", desktop="2"); check("no answer after the tab was made: the tab is mentioned", "Already done: the tab is open on Desktop 2" in said, said)
screens = {"Built-in Retina Display": [1, 2], "DELL": [3]}
d = desk(screens=screens); d.faults["read2"] = lambda: (d.displays.pop(), setattr(d, "spaces", [s for s in d.spaces if s.display == "D0"]), [setattr(x, "spaces", (101,)) for x in d.windows if x.spaces == (103,)])
said = do(e.there_web, query="x", desktop="3"); check("screen unplugged meanwhile, its windows land here: stops", "isn't on" in said and not tabs(d), (said, d.effects))
d = desk(); d.faults["opened"] = lambda: (setattr(d, "touched_at", 0.0), setattr(d, "clipboard", 9)); said = do(e.there_web, query="x", desktop="2"); check("the user types and copies at the same time: untouched", "open on Desktop 2" in said and d.front == "Code" and d.clipboard == 9, said)
# two at one window, two at two
d = desk(); hold = threading.Event(); d.faults["state"] = lambda: hold.wait(10); e.WAIT, waited = 0.1, e.WAIT
do(e.there_web, query="a", desktop="2"); until(lambda: tabs(d)); second = do(e.there_web, query="b", desktop="2"); check("two tasks at one window: never both", "still busy there" in second and len(tabs(d)) == 1, (second, d.effects))
do(e.there_web, query="c", desktop="3"); check("another window goes on meanwhile", until(lambda: len(tabs(d)) == 2) and tabs(d)[1].startswith("tab@3"), d.effects)
hold.set(); fd.settle(); check("and all locks are free after", not tasks._held, tasks._held)
# cancelled while the step is on its way: what it did is said
d = desk(); hold = threading.Event()
def slow(): tasks.current().acting = True; hold.wait(3)
d.faults["opened"] = slow; do(e.there_web, query="a", desktop="2"); until(lambda: tabs(d)); threading.Timer(0.2, hold.set).start()
with quiet(): said = tasks.TASKS.command("cancel that")
check("cancelled during the step: waits and says the tab is there", "Already done: the tab is open on Desktop 2" in said and len(tabs(d)) == 1, said)
d = desk(); hold = threading.Event(); d.faults["opened"] = slow; tasks.SETTLE, settle = 0.2, tasks.SETTLE; do(e.there_web, query="a", desktop="2"); until(lambda: tabs(d))
with quiet(): said = tasks.TASKS.command("cancel that")
check("still not back: says it may happen yet", "may still happen" in said, said); hold.set(); tasks.SETTLE = settle; e.WAIT = waited; fd.settle()

# add_pages: a Chrome window that can't be told apart (minimized, or two in one place) loses only its own pages, never the windows after it.
saved_pages, saved_own = apps.pages, apps.own_id
apps.pages = lambda app: {"11": [("Mail", "https://mail.example")], "33": [("News", "https://news.example")]} if app == apps.CHROME else {}
def fake_own(w):
    if w.id == 2:
        raise LookupError("I can't tell the Chrome windows there apart, so I haven't touched them.")
    return {1: "11", 3: "33"}[w.id]
apps.own_id = fake_own
ws = [spaces.Window(i, 900, apps.CHROME, f"w{i}") for i in (1, 2, 3)]
out = io.StringIO()
with redirect_stdout(out):
    real_add_pages(ws)
check("add_pages: the windows before and after an unknown one keep their pages", ws[0].pages == [("Mail", "https://mail.example")] and ws[2].pages == [("News", "https://news.example")], [w.pages for w in ws])
check("add_pages: the unknown one gets none, not a guess", ws[1].pages == [], ws[1].pages)
check("add_pages: the unknown window and the error are logged", "window 2" in out.getvalue() and "LookupError" in out.getvalue() and "apart" in out.getvalue(), out.getvalue())
apps.pages = lambda app: (_ for _ in ()).throw(RuntimeError("Chrome isn't answering"))
ws = [spaces.Window(1, 900, apps.CHROME, "w1")]
with redirect_stdout(io.StringIO()):
    real_add_pages(ws)
check("add_pages: tabs unreadable: none, no error out", ws[0].pages == [])
apps.pages, apps.own_id = saved_pages, saved_own

print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
