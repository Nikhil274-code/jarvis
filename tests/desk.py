"""Native bridge regression tests. No live windows, global registration, clipboard or input."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis.ui import desk, hotkey


class Panel:
    def __init__(self):
        self.visible, self.key, self.alpha, self.ignore = True, True, 1, False
    def isVisible(self): return self.visible
    def isKeyWindow(self): return self.key
    def alphaValue(self): return self.alpha
    def setAlphaValue_(self, value): self.alpha = value
    def setIgnoresMouseEvents_(self, value): self.ignore = value
    def makeKeyWindow(self): self.key = True
    def orderOut_(self, _): self.key = self.visible = False
    def orderFrontRegardless(self): self.visible = True
    def makeFirstResponder_(self, view): self.focus = view
    def occlusionState(self): return desk.VISIBLE


def setup():
    item = SimpleNamespace(panels={"main": Panel()}, pages={"main": "page"}, asides={}, ready=set(), shown=set(), timer=None,
                           files={}, pinned={}, _target=Mock(), drafts={}, blocked_keys=set(), orphan=False, key=None)
    item._front = Mock(return_value=SimpleNamespace(processIdentifier=lambda: 88))
    item._send, item._page, item._run, item._keep = Mock(), Mock(), Mock(), Mock()
    for name in ("_see", "_drop", "_add", "_chips", "_jarvis"):
        setattr(item, name, getattr(desk.Desk, name).__get__(item))
    return item


class Cases(unittest.TestCase):
    def setUp(self):
        self.item = setup()
        self.p = self.item.panels["main"]
        self.enterContext(patch.object(desk.AppHelper, "callLater", side_effect=lambda _delay, cb: cb()))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))/"draft.txt"
        self.path.write_text("harmless")
    def test_nested(self):
        d=self.item
        desk.Desk.aside(d, 1, True)
        self.assertFalse(self.p.key)
        self.assertEqual(self.p.alpha, 0)
        self.assertTrue(self.p.ignore)
        d._send.assert_called_with({"cmd":"aside", "n":1})
        desk.Desk.aside(d, 2, False)
        desk.Desk.aside_over(d, 1)
        self.assertFalse(self.p.key)
        desk.Desk.aside_over(d, 2)
        self.assertTrue(self.p.key)
        self.assertEqual(self.p.focus, "page")
        self.assertFalse(self.p.ignore)
    def test_switch(self):
        desk.Desk.aside(self.item, 8, False)
        self.item._front.return_value=SimpleNamespace(processIdentifier=lambda: 77)
        desk.Desk.aside_over(self.item, 8)
        self.assertFalse(self.p.key)
    def test_no_ack_on_failed_resign(self):
        self.p.orderOut_=Mock()
        desk.Desk.aside(self.item, 1, False)
        self.item._send.assert_not_called()
    def test_must_not_reopen_while_typing(self):
        self.item.asides[1] = True
        desk.Desk.open(self.item)
    def test_telemetry_hidden(self):
        d=self.item
        d.shown.add("main")
        d.ready.add("main")
        d.timer=timer=Mock()
        self.p.visible=False
        d._see("main")
        timer.invalidate.assert_called_once()
        d._run.assert_called_with("main", "face.hide()")
        self.assertIsNone(d.timer)
    def test_drop(self):
        d=self.item
        d._drop("main",[self.path])
        fid=next(iter(d.files))
        self.assertNotIn(str(self.path),str(d._page.call_args))
        desk.Desk.on_submit(d, "quick", {"files":[fid], "id":"a", "text":"test"})
        d._send.assert_not_called()
        desk.Desk.on_submit(d, "main", {"files":[fid], "id":"b", "text":"test"})
        self.assertFalse(d.files)
        d._send.assert_called_once()
        self.assertEqual(d._send.call_args.args[0]["front_pid"], 88)
    def test_changed_draft_target(self):
        d = self.item
        with patch.object(desk.readings,"window_identity",side_effect=[(12,"A"),(14,"B"),(14,"B")]):
            desk.Desk.on_edit(d,"main",{"active":True})
            msg={"files":[],"id":"a","text":"Read this"}
            desk.Desk.on_submit(d,"main",msg)
            d._send.assert_not_called()
            self.assertIn("Read this",str(d._page.call_args_list))
            desk.Desk.on_submit(d,"main",dict(msg,id="b"))
            self.assertEqual(d._send.call_args.args[0]["front_window"],14)

    def test_opening_does_not_choose_the_target(self):
        d = self.item
        d.uses, d.filling = {"main":0}, None
        for name in ("_build","_tell_up","_on_a_screen"): setattr(d,name,Mock(return_value=True))
        self.p.frame=lambda:desk.NSMakeRect(0,0,900,700); self.p.makeKeyAndOrderFront_=lambda _:None
        d.on_edit=Mock()
        desk.Desk.open(d,"main")
        d.on_edit.assert_not_called()
        d.pinned["main"]=(1,1)
        desk.Desk.open(d,"main")
        d.on_edit.assert_called_once()

    def test_clipboard_detach(self):
        d=self.item
        with patch.object(desk,"_thumbnail",return_value="data:image/png;base64,b2s="):
            d._add("main",self.path,"image","sample",True)
        fid=next(iter(d.files))
        desk.Desk.on_detach(d,"quick",{"id":fid})
        self.assertTrue(self.path.exists())
        desk.Desk.on_detach(d,"main",{"id":fid})
        self.assertFalse(self.path.exists())
    def test_no_missing_file_submission(self):
        d=self.item
        d._drop("main",[self.path])
        self.path.unlink()
        desk.Desk.on_submit(d,"main",{"files":list(d.files),"id":"a","text":"test"})
        d._send.assert_not_called()
    def test_bad_attachment(self):
        d=self.item
        link=self.path.with_suffix(".lnk")
        link.symlink_to(self.path)
        d._drop("main",[link,self.path.parent])
        self.assertFalse(d.files)
        self.assertTrue(self.path.exists())
    def test_hotkey(self):
        with patch.object(hotkey, "_of_macos",return_value=set()),patch.object(hotkey, "_launchers",return_value={(49,hotkey.OPTION):"May be used"}),patch.object(hotkey, "register",return_value=None) as register:
            d=self.item
            self.assertFalse(desk.Desk._register(d,"opt+space"))
            register.assert_not_called()
            d.key=Mock(about="ctrl+opt+space")
            self.assertFalse(desk.Desk._register(d,"ctrl+opt+j"))
            d.key.release.assert_not_called()
            self.assertIn("ctrl+opt+j",d.blocked_keys)
    def test_register_failure(self):
        with patch.object(hotkey,"_carbon") as carbon, patch.object(hotkey,"_installed",False):
            carbon.InstallEventHandler.return_value=-1
            self.assertIsNone(hotkey.register("opt+space",lambda:None))
            carbon.RegisterEventHotKey.assert_not_called()
    def test_multiple_monitors(self):
        screens = [SimpleNamespace(visibleFrame=lambda:desk.NSMakeRect(0,0,1280,720)),
                   SimpleNamespace(visibleFrame=lambda:desk.NSMakeRect(-1600,20,1600,900))]
        with patch.object(desk,"NSScreen") as monitor:
            monitor.screens.return_value=screens
            self.assertTrue(desk.Desk._on_a_screen([-1500,40,1300,800]))
            self.assertFalse(desk.Desk._on_a_screen([-1500,-500,1300,800]))


if __name__=="__main__":
    unittest.main()
