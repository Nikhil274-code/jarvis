"""Jarvis's own hidden browser: loads any page in an off-screen WebKit view, waits for it to fill in, presses
"more results" buttons, and prints what it found as JSON. It never touches your browser: reading Safari
failed whenever Safari was full screen on another desktop (macOS doesn't load a tab there).

    python -m jarvis.tools.page_reader URL '{"labelRegex": "^From\\\\s", "moreRegex": "...", "cards": true}'
    -> {"title": "...", "url": "...", "text": "...", "labels": [...], "cards": [{"text": "...", "href": "..."}]}

labels: every aria-label matching labelRegex (Google's travel pages describe each result in one).
cards: each block of the page that shows one price (a product, a hotel, a result), with its first link.
text: the page's visible text, at most TEXT_CHARS.
alts: with "alts": true, the text of the page's visible pictures, in order (weather icons say "Sunny").
links: with "linkRegex", every link on the page whose address matches it, in page order.
results: with "results": true, a search page's results in order, [{"title", "href", "site"}]: links to other sites with a heading.
waitRegex: read until the page's text matches it, instead of until it stops changing.
state: with "stateVar", that global of the page (e.g. "__INITIAL_STATE__"): data a page carries but doesn't show.

Exit code 1: the page or the script failed. Exit code 2: no answer within TIMEOUT_SECONDS.
Run by jarvis/tools/research.py as its own process, because WebKit needs a main thread with a run loop.
"""

import json
import os
import sys

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyProhibited, NSBackingStoreBuffered, NSWindow,
                    NSWindowStyleMaskBorderless)
from Foundation import NSURL, NSURLRequest, NSMakeRect, NSObject, NSTimer
from PyObjCTools import AppHelper
from WebKit import WKContentWorld, WKWebView, WKWebViewConfiguration

TIMEOUT_SECONDS = 150
LOAD_SECONDS = 15  # per try; results are usually there in 2 s, or not at all until a reload
TRIES = 4
MORE_ROUNDS = 8
TEXT_CHARS = 60000
MAX_CARDS = 400
# Google serves a stripped page to browsers it doesn't know.
SAFARI_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")

COLLECT_JS = r"""
const sleep = ms => new Promise(r => setTimeout(r, ms));
const labelRe = opts.labelRegex ? new RegExp(opts.labelRegex) : null;
const moreRe = opts.moreRegex ? new RegExp(opts.moreRegex, 'i') : null;
// waitRegex: keep reading until the page's text matches it (pages like Maps that label nothing).
const waitRe = opts.waitRegex ? new RegExp(opts.waitRegex) : null;
const PRICE = /(?:₹|Rs\.?\s?|INR\s?|US\$|\$|€|£)\s?\d[\d,]*(?:\.\d+)?/g;
const labels = new Set(), cards = new Map();
let text = '';
const prices = s => (s.match(PRICE) || []).length;
const visible = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
// Pages draw their results, then may redraw them (for a moment, or back to "Loading"), so everything
// seen is kept rather than only what is on the page at the end.
const gather = () => {
    if (labelRe) for (const e of document.querySelectorAll('[aria-label]')) {
        const l = e.getAttribute('aria-label');
        if (labelRe.test(l)) labels.add(l);
    }
    if (opts.cards) {
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        const tops = new Set();
        for (let node; (node = walker.nextNode()) && cards.size < opts.maxCards; ) {
            if (!prices(node.textContent) || !node.parentElement || !visible(node.parentElement)) continue;
            // Grow from the price to the largest block that is still about one thing: at most two prices
            // (a sale price and the old one) and not a whole column of results.
            let el = node.parentElement;
            while (el.parentElement && el.parentElement !== document.body) {
                const t = el.parentElement.innerText || '';
                if (prices(t) > 2 || t.length > 700) break;
                el = el.parentElement;
            }
            tops.add(el);
        }
        for (const el of tops) {
            if ([...tops].some(o => o !== el && o.contains(el))) continue;
            const t = (el.innerText || '').trim();
            if (t.length < 15 || cards.has(t)) continue;
            const a = el.closest('a[href]') || el.querySelector('a[href]');
            cards.set(t, a ? a.href : '');
        }
    }
    const now = document.body ? document.body.innerText : '';
    if (now.length > text.length) text = now;
    return labels.size + cards.size + (labelRe || opts.cards ? 0 : Math.floor(text.length / 500));
};
const moreButton = () => moreRe && [...document.querySelectorAll('button, [role=button], a')].find(b =>
    visible(b) && moreRe.test((b.getAttribute('aria-label') || b.innerText || '').trim()));
// Google's robot check, or its results refused ("Oops, something went wrong"): too many searches from
// this Mac. Jarvis never tries to get past it, and reloading only makes it last longer.
const blocked = () => /\/sorry\//.test(location.href) ||
    /unusual traffic from your computer network|Oops, something went wrong/.test(document.body ? document.body.innerText : '');
// Checked every POLL ms; the page counts as finished once its results stop changing for a second.
// (Checking once a second and waiting 3 s cost ~3 s per page on pages already done after ~1 s.)
const POLL = 250, STEADY = Math.round(1000 / POLL);
let previous = -1, steady = 0;
for (const end = Date.now() + loadMs; Date.now() < end && (waitRe ? !waitRe.test(text) : steady < STEADY); ) {
    await sleep(POLL);
    if (blocked()) return JSON.stringify({blocked: true, labels: [], cards: [], text: '', expanded: true,
                                          title: document.title, url: location.href});
    const n = gather();
    steady = n && n === previous ? steady + 1 : 0;
    previous = n;
}
// No button at all means the list was already complete.
let expanded = !moreButton();
for (let round = 0; round < opts.moreRounds; round++) {
    const button = moreButton();
    if (!button) break;
    const before = gather();
    button.click();
    for (const end = Date.now() + 8000; Date.now() < end && gather() <= before; ) await sleep(POLL);
    if (gather() <= before) break;  // the page redrew and the button did nothing
    expanded = true;
}
// After "more" the rest of the list is drawn bit by bit: read until it stops growing.
previous = -1; steady = 0;
for (const end = Date.now() + (expanded && moreRe ? 15000 : 0); Date.now() < end && steady < STEADY; ) {
    await sleep(POLL);
    const n = gather();
    steady = n === previous ? steady + 1 : 0;
    previous = n;
}
const alts = opts.alts ? [...document.images].filter(visible).map(i => i.alt).filter(Boolean) : [];
const linkRe = opts.linkRegex ? new RegExp(opts.linkRegex, 'i') : null;
const links = linkRe ? [...new Set([...document.links].map(a => a.href).filter(h => linkRe.test(h)))] : [];
const results = [], seen = new Set();
// Google sends every result through its own /goto address, and names the site beside the title.
if (opts.results) for (const h of document.querySelectorAll('h2, h3, [role=heading]')) {
    const a = h.closest('a[href]') || h.querySelector('a[href]'), title = h.innerText.trim();
    if (!a || !title || !visible(h) || !/^https?:$/.test(a.protocol) || seen.has(title)) continue;
    const outside = a.hostname !== location.hostname;
    if (!outside && !/^\/(goto|url)$/.test(a.pathname)) continue;
    const cite = a.querySelector('cite') || (a.parentElement.parentElement || a).querySelector('cite');
    seen.add(title);
    results.push({title, href: a.href, site: outside ? a.hostname : ((cite ? cite.innerText : '').match(/^(?:https?:\/\/)?((?:[\w-]+\.)+[a-z]{2,})(?![\w+])/i) || ['', ''])[1]});
}
const state = opts.stateVar ? (window[opts.stateVar] ?? null) : null;
return JSON.stringify({state, alts, links, results, labels: [...labels], cards: [...cards].map(([text, href]) => ({text, href})),
                       text: text.slice(0, opts.textChars), expanded, title: document.title, url: location.href});
"""


class Reader(NSObject):
    @objc.python_method
    def start(self, url, opts):
        self.opts = {"labelRegex": "", "moreRegex": "", "cards": False, "alts": False, "moreRounds": MORE_ROUNDS,
                     "textChars": TEXT_CHARS, "maxCards": MAX_CARDS, "linkRegex": "", **opts}
        config = WKWebViewConfiguration.alloc().init()
        # A window nobody sees counts as hidden, and WebKit then stalls the page. These switch that off.
        prefs = config.preferences()
        for switch in ("_setHiddenPageDOMTimerThrottlingEnabled:", "_setPageVisibilityBasedProcessSuppressionEnabled:"):
            if prefs.respondsToSelector_(switch):
                getattr(prefs, switch.replace(":", "_"))(False)
        # In a window kept off screen: pages draw lists as they're "seen", which needs a window.
        frame = NSMakeRect(-20000, -20000, 1400, 1000)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        self.view = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, 1400, 1000), config)
        self.view.setCustomUserAgent_(SAFARI_UA)
        if self.view.respondsToSelector_("_setWindowOcclusionDetectionEnabled:"):
            self.view._setWindowOcclusionDetectionEnabled_(False)
        self.view.setNavigationDelegate_(self)
        self.window.setContentView_(self.view)
        self.window.orderFrontRegardless()
        self.started, self.tries, self.short_retries, self.generation = False, 0, 0, 0
        self.labels, self.cards, self.page = {}, {}, None
        self.view.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))

    def webView_didFinishNavigation_(self, view, navigation):
        if self.started:  # pages redirect; collect once per load
            return
        self.started = True
        self.tries += 1
        generation = self.generation
        view.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            COLLECT_JS, {"loadMs": LOAD_SECONDS * 1000, "opts": self.opts}, None,
            WKContentWorld.pageWorld(), lambda result, error: generation == self.generation and self.done(result, error))

    def webView_didStartProvisionalNavigation_(self, view, navigation):
        # A page that moves itself on after loading (Bing adds "&rdr=1" a moment later) kills the script reading
        # it, whose answer then never comes: read the new page instead of waiting out the timeout.
        if self.started:
            self.started = False
            self.generation += 1

    def webView_didFailNavigation_withError_(self, view, navigation, error):
        fail(f"page failed: {error.localizedDescription()}")

    def webView_didFailProvisionalNavigation_withError_(self, view, navigation, error):
        fail(f"page failed: {error.localizedDescription()}")

    @objc.python_method
    def done(self, result, error):
        if error is not None:
            info = error.userInfo() or {}
            fail(f"script failed: {info.get('WKJavaScriptExceptionMessage') or error.localizedDescription()} "
                 f"(line {info.get('WKJavaScriptExceptionLineNumber')})")
        page = json.loads(result)
        if page.get("blocked"):
            print(json.dumps({"blocked": True, "title": page["title"], "url": page["url"], "text": "",
                              "labels": [], "cards": []}), flush=True)
            os._exit(0)
        # Kept across reloads, in page order.
        self.labels.update(dict.fromkeys(page["labels"]))
        self.cards.update((c["text"], c["href"]) for c in page["cards"])
        if self.page is None or len(page["text"]) > len(self.page["text"]):
            self.page = page
        found = self.labels if self.opts["labelRegex"] else self.cards if self.opts["cards"] else len(page["text"]) > 300
        # Sometimes a page never draws its results in this view, or redraws before "more" can be pressed;
        # a reload usually does better.
        retry = not found or (not page["expanded"] and self.short_retries < 1)
        if retry and self.tries < TRIES:
            self.short_retries += bool(found)
            self.started = False
            self.view.reload()
            return
        print(json.dumps({"title": self.page["title"], "url": self.page["url"], "text": self.page["text"],
                          "alts": self.page.get("alts", []), "links": self.page.get("links", []),
                          "results": self.page.get("results", []),
                          "state": self.page.get("state"),
                          "labels": list(self.labels),
                          "cards": [{"text": t, "href": h} for t, h in self.cards.items()]}), flush=True)
        os._exit(0)

    def timeout_(self, timer):
        fail("timed out", 2)


def fail(message: str, code: int = 1):
    print(message, file=sys.stderr, flush=True)
    os._exit(code)  # SystemExit raised inside an AppKit callback is caught and logged, not obeyed


def main(argv: list[str]):
    if len(argv) not in (1, 2):
        sys.exit("usage: python -m jarvis.tools.page_reader URL [OPTIONS_JSON]")
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyProhibited)  # no Dock icon, never takes focus
    reader = Reader.alloc().init()
    reader.start(argv[0], json.loads(argv[1]) if len(argv) == 2 else {})
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        TIMEOUT_SECONDS, reader, "timeout:", None, False)
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main(sys.argv[1:])
