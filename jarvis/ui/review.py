"""The window in which the user goes through what Jarvis may learn (jarvis/learning.py): python -m jarvis.ui.review
A process of its own, only while it is open. Everything stays on this Mac; the page loads nothing from anywhere."""

import json

import objc
from AppKit import (NSApp, NSApplication, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSWindow, NSWindowStyleMaskClosable,
                    NSWindowStyleMaskMiniaturizable, NSWindowStyleMaskResizable, NSWindowStyleMaskTitled)
from Foundation import NSURL, NSMakeRect, NSObject
from PyObjCTools import AppHelper
from WebKit import WKWebView, WKWebViewConfiguration

from jarvis import learning
from jarvis.config import ROOT

PAGE = ROOT / "jarvis" / "ui" / "review.html"


def answer(message: dict) -> dict:
    """Does what was pressed, and returns what the page shows next."""
    if message.get("undo"):
        learning.undo()
    elif message.get("ids"):
        learning.decide(message["ids"], message["answer"], message.get("means", ""))
    return {"groups": learning.groups(), "undo": bool(learning.last_batch())}


class Window(NSObject, protocols=[objc.protocolNamed("WKNavigationDelegate"), objc.protocolNamed("WKScriptMessageHandler")]):
    def init(self):
        self = objc.super(Window, self).init()
        setup = WKWebViewConfiguration.alloc().init()
        setup.userContentController().addScriptMessageHandler_name_(self, "review")
        style = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, 640, 680), style, NSBackingStoreBuffered, False)
        self.window.setTitle_("What Jarvis may learn")
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        self.web = WKWebView.alloc().initWithFrame_configuration_(self.window.contentView().bounds(), setup)
        self.web.setAutoresizingMask_(18)  # wide and high with the window
        self.web.setNavigationDelegate_(self)
        self.window.contentView().addSubview_(self.web)
        self.web.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(PAGE)), NSURL.fileURLWithPath_(str(PAGE)))
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        return self

    @objc.python_method
    def show(self, data):
        self.web.evaluateJavaScript_completionHandler_(f"show({json.dumps(data)})", None)

    def webView_didFinishNavigation_(self, web, navigation):
        self.show(answer({}))

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        self.show(answer(json.loads(message.body())))

    def windowWillClose_(self, note):
        AppHelper.stopEventLoop()


if __name__ == "__main__":
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    window = Window.alloc().init()
    NSApp.activateIgnoringOtherApps_(True)
    AppHelper.runEventLoop()
