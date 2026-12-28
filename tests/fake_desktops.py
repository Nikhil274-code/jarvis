"""A pretend Mac with several desktops and screens. Only the calls that reach macOS or an app are replaced (jarvis/spaces.py read,
jarvis/background_apps.py, what focus.py sees); finding the window, binding to it, looking again, locks and tasks are the real code."""

import copy
import tempfile
import threading
import time
from pathlib import Path

import jarvis.tools  # noqa: F401  (first, as in Jarvis itself)
from jarvis import background_apps as apps, focus, spaces, tasks


class Desk:
    """windows: [id, app, desktop number or "full", title, [[tab title, address], ...]]. screens: {name: [desktop numbers]}, the first one is
    where the user is."""

    def __init__(self, current=1, desktops=(1, 2, 3), windows=(), screens=None, showing=None, front="Code", full=(), docs=None, terminals=None, faults=None):
        self.displays = [spaces.Display(f"D{i}", name, i == 0, 1500.0 * i, 0.0, (1500.0, 950.0)) for i, name in enumerate(screens or {"Built-in Retina Display": list(desktops)})]
        rows = list((screens or {"": list(desktops)}).values())
        showing = {0: current, **{i: row[0] for i, row in enumerate(rows) if i}} | {int(k): v for k, v in (showing or {}).items()}
        self.spaces = [spaces.Space(100 + n, f"u{n}", f"D{i}", n, showing[i] == n) for i, row in enumerate(rows) for n in row]
        self.spaces += [spaces.Space(900 + i, f"full-{a}", "D0", None, current == f"full:{a}") for i, a in enumerate(full)]
        self.pids, self.windows = {}, []
        for w in windows:
            self.add(*w)
        self.front, self.clipboard, self.touched_at = front, 7, 999.0
        self.docs, self.terminals, self.faults = {int(k): v for k, v in (docs or {}).items()}, dict(terminals or {}), dict(faults or {})
        self.effects, self.boot, self.reads, self.next = [], {}, 0, 5000

    def add(self, id, app, desktop, title="", tabs=()):
        on = next(s for s in self.spaces if s.number == desktop or (s.number is None and s.uuid == f"full-{app}" and desktop == "full"))
        display = next(d for d in self.displays if d.id == on.display)
        pid = self.pids.setdefault(app, 4000 + len(self.pids))
        w = spaces.Window(id, pid, app, title, (on.id,), (display.x + 20 + id % 7, 40.0, 1000.0, 700.0), len(self.windows), on.current)
        w.tabs = [tuple(t) for t in tabs]
        self.windows.append(w)
        return w

    def get(self, id):
        return next((w for w in self.windows if w.id == int(id)), None)

    def did(self, kind, window, *what):
        where = next((s for s in self.spaces if window and s.id in window.spaces), None)
        self.effects.append(f"{kind}@{where.number or 'full' if where else '?'}:" + " ".join([window.app if window else "", *map(str, what)]))

    def fault(self, name):
        """A fault happens once; a callable changes the pretend Mac, an exception is raised."""
        f = self.faults.pop(name, None)
        if isinstance(f, BaseException):
            raise f
        return f() if callable(f) else f


D = Desk()


def use(desk: Desk) -> Desk:
    global D
    D = desk
    return desk


def _need(window):
    if (now := D.get(window.id if hasattr(window, "id") else window)) is None:
        raise RuntimeError("Invalid index. (-1719)")
    return now


def install():
    focus.STOOD_DOWN = Path(tempfile.mkdtemp()) / "methods.json"
    focus.moment = lambda: {"app": D.front, "clipboard": D.clipboard}
    focus.touched = lambda: D.touched_at

    def read(app=""):
        D.reads += 1
        D.fault(f"read{D.reads}")
        found = [copy.copy(w) for w in D.windows if not app or w.app == app]
        for w in found:
            w.pages = []
        # a window macOS lists without saying its desktop: spaces ()
        return spaces.Map(list(D.displays), list(D.spaces), [w for w in found if w.spaces], unplaced=[w.id for w in found if not w.spaces])
    spaces.read = read
    spaces.started = lambda pid: D.boot.get(pid, 1.0)

    def add_pages(windows):
        for w in windows:
            if w.app in apps.BROWSERS and (now := D.get(w.id)):
                w.pages = list(getattr(now, "tabs", []))
    apps.add_pages = add_pages

    def open_page(app, window, url):
        D.fault("open")
        tasks.check_cancelled()  # as _ask does, right before the script goes out
        w = _need(window)
        w.tabs.append((f"page at {url.split('/')[2]}", url))
        D.did("tab", w, url)
        D.fault("opened")
        return {"window": w.id, "tab": len(w.tabs) - 1}
    apps.open_page = open_page

    def page_state(app, ref):
        D.fault("state")
        w = _need(ref["window"])
        title, url = w.tabs[ref["tab"]]
        if D.faults.get("page") == "fails":
            return "Failed to open page", url, False, ""
        if D.faults.get("page") == "hangs":
            return "", url, True, ""
        return title, url, False, "words on the page"
    apps.page_state = page_state

    def new_window(app, url=""):
        D.fault("new")
        if not apps.can(app, "new_window"):
            raise apps.CantThere(f"{app} always jumps to the front when it opens a window, so I left it.")
        plain = [s for s in D.spaces if s.number and s.display == "D0"]
        at = next((s for s in plain if s.current), plain[0])
        D.next += 1
        w = D.add(D.next, app, at.number, "Start Page", [("Start Page", url)])
        D.did("window", w)
    apps.new_window = new_window
    apps.page_text = lambda app, window: (_need(window).tabs[0][0], D.docs.get(window.id, "words on the page")) if apps.can(app, "read") else apps_page_text(app, window)
    apps.document_text = lambda window: D.docs.get(_need(window).id, "")

    def add_text(window, text):
        D.fault("add")
        tasks.check_cancelled()  # as _ask does, right before the script goes out
        w = _need(window)
        D.docs[w.id] = (D.docs.get(w.id, "") + "\n" + text).strip()
        D.did("text", w, text.replace("\n", " / "))
        return w.title or "the document"
    apps.add_text = add_text

    def add_rows(window, rows):
        D.fault("add")
        tasks.check_cancelled()  # as _ask does, right before the script goes out
        w = _need(window)
        D.did("rows", w, " / ".join(", ".join(r) for r in rows))
        return w.title or "the sheet"
    apps.add_rows = add_rows

    def show_folder(window, folder):
        D.fault("folder")
        D.did("folder", _need(window), folder.name)
    apps.show_folder = show_folder

    def terminal_state(window):
        w = _need(window)
        return {"busy": False, "tty": f"/dev/ttys{w.id:03}", "last": "nik@mac jarvis-site % ", "text": "ready", "folder": None, **D.terminals.get(str(w.id), {})}
    apps.terminal_state = terminal_state

    def run_there(window, command):
        D.fault("run")
        tasks.check_cancelled()  # as _ask does, right before the script goes out
        w = _need(window)
        apps.ready_for_command(terminal_state(w))
        D.did("ran", w, command)
        done = Path(tempfile.mkdtemp(prefix="jarvis-run-")) / "status"
        took, code = D.faults.get("takes", 0.05), D.faults.get("code", 0)
        if took is not None:
            threading.Timer(took, lambda: done.write_text(f"{code}\n")).start()
        D.fault("ran")
        return done
    apps.run_there = run_there

    def interrupt(window):
        D.did("interrupted", _need(window))
        return True
    apps.interrupt = interrupt

    def place(window, left, top, right, bottom):
        D.fault("place")
        w = _need(window)
        screen = next(d for d in D.displays if d.x <= (left + right) / 2 < d.x + d.size[0])
        on = next(s for s in D.spaces if s.display == screen.id and s.current)
        if not D.faults.get("stuck"):
            w.spaces, w.bounds = (on.id,), (left, top, right - left, bottom - top)
        D.did("moved", w)
    apps.place = place

    from jarvis.tools import windows

    def switch(to):
        D.effects.append(f"switched:{to}")
        return f"Switched to desktop {to}."
    windows.switch_desktop = switch
    tasks.TASKS.__init__()


def apps_page_text(app, window):
    raise apps.CantThere("Chrome doesn't let me read a page without bringing it to the front. Safari does.")


def settle(seconds=3.0):
    """Waits until no background task is running."""
    end = time.monotonic() + seconds
    while tasks.TASKS.running() and time.monotonic() < end:
        time.sleep(0.02)
