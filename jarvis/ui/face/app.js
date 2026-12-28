// The page of Jarvis's window and of the quick command. It shows what jarvis/ui/desk.py tells it (face.on) and hands back what is
// typed and pressed (tell). It decides nothing about commands: they run in Jarvis itself (jarvis/console.py).
"use strict";

const $ = id => document.getElementById(id), body = document.body, input = $("input"), lines = $("lines");
const quick = document.documentElement.dataset.view === "quick" || location.hash === "#quick" || (location.protocol === "http:" && new URLSearchParams(location.search).get("s") === "quick");
if (quick) document.documentElement.classList.add("quick");
const tell = message => window.webkit?.messageHandlers?.jarvis ? webkit.messageHandlers.jarvis.postMessage(message) : (window.OUT ||= []).push(message);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const icon = name => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", "#i-" + name); s.append(u); return s; };

const now = {online: null, state: "asleep", speaking: false, muted: false, doing: "", demo: "", demoText: "", tasks: [], running: null, queued: 0, ask: null, trouble: "", settings: {}, files: [], started: 0, loaded: false, latency: null, moving: false};
let core = null, sound = 0;

// -- the core -----------------------------------------------------------------------------------------
const still = matchMedia("(prefers-reduced-motion: reduce)");
function build() {
  if (core && !core.lost) return;
  try { core = quick ? new Core($("mini"), {count: 2600, rings: 0, ground: [0,0,0], cap: 2}) : new Core($("core")); }
  catch (e) { core = null; tell({do: "log", text: "the core can't be drawn: " + e.message}); return; }
  calm(); paint();
}
const resting = () => still.matches || !!now.settings.calm;
function calm() { if (core) core.calm = resting(); body.classList.toggle("calm", resting()); }
still.addEventListener("change", calm);
const mode = () => now.online === false ? "offline" : now.ask || now.trouble ? "attention" : now.speaking ? "speaking" : now.doing || now.demo === "playing" || now.moving ? "executing"
  : now.state === "thinking" || now.running ? "thinking" : now.state === "listening" ? "listening" : now.demo === "paused" ? "paused" : "standby";

// -- movement ------------------------------------------------------------------------------------------
const EASE = "cubic-bezier(.2, .7, .2, 1)", moves = () => !resting() && !document.hidden;
function fade(node, rise = 0) { if (moves()) node.animate([{opacity: 0, transform: `translateY(${rise}px)`}, {opacity: 1, transform: "none"}], {duration: 280, easing: EASE}); }
function swap(node, text) { if (node.textContent === text) return; node.textContent = text; if (moves()) node.animate([{opacity: .15}, {opacity: 1}], {duration: 260, easing: "ease-out"}); }
function resize(node, change) {
  const from = node.offsetHeight; change(); const to = node.offsetHeight;
  if (from !== to && moves()) node.animate([{height: from + "px", overflow: "clip"}, {height: to + "px", overflow: "clip"}], {duration: 300, easing: EASE});
}
const counts = new Map();
function count(node, to, show) {                                                // counts to the number in the second its dial takes to turn
  const from = counts.get(node)?.value; clearInterval(counts.get(node)?.timer);
  const c = {value: to}; counts.set(node, c);
  if (from === undefined || from === to || !moves()) return show(to);
  const start = performance.now(); c.value = from;
  c.timer = setInterval(() => {
    const part = Math.min(1, (performance.now() - start)/1000), value = Math.round(from + (to - from)*part);
    if (value !== c.value) show(c.value = value);
    if (part === 1) clearInterval(c.timer);
  }, 42);
}

// -- what is going on ----------------------------------------------------------------------------------
const WORDS = {paused: ["PAUSED", "Waiting to resume."], offline: ["OFFLINE", "Jarvis isn't running. This window reconnects by itself."], attention: ["APPROVAL REQUIRED", "Review the pending action."], speaking: ["SPEAKING", "Answering aloud."],
  executing: ["EXECUTING", ""], thinking: ["THINKING", "Working on your request."], listening: ["LISTENING", "Waiting for your instruction."], standby: ["STANDBY", "Ready."]};
// The side column is a view of the session. It never runs a command when changing views.
let view = "", viewToken = "", showSystem = false, pendingAutomation = false;
let receiptIds = null, lastFlight = null;
const shortlist = new Map();
const outcomes = {BLOCKED:"Blocked", DECLINED:"Declined", VERIFIED:"Verified", RETURNED:"Result returned", CANCELLED:"Cancelled",
  FAILED:"Failed", PARTIALLY_COMPLETED:"Partly completed", UNKNOWN_AFTER_DISPATCH:"Outcome uncertain"};
function column() {
  if (quick) return;
  const active = !!(now.running || now.tasks.length || now.demo || now.moving || now.doing || now.trouble || now.speaking || now.state === "thinking");
  if (!active) showSystem = false;
  $("private-view").hidden = !view;
  $("w-personal").setAttribute("aria-pressed", String(["personal","history","memory"].includes(view)));
  $("now").hidden = !!(view || now.ask || (now.online && (!active || showSystem)));
  $("system").hidden = !!(view || now.ask || (!showSystem && active) || !now.online);
  $("system-toggle").hidden = !!(view || now.ask || !active || !now.online);
  $("system-toggle").textContent = showSystem ? "Back to activity" : "Show system";
}
function clearView() {
  view = viewToken = "";
  $("view-body").replaceChildren();
  $("view-title").textContent = "";
  $("right").scrollTop = 0;
  paint();
}
function home() {
  showSystem = pendingAutomation = false;
  clearView(); closeMenu(); input.focus();
}
function row(label, note, click) {
  const item = el(click ? "button" : "p", "", label);
  if (note) item.append(el("small", "", note));
  if (click) item.onclick = click;
  $("view-body").append(item);
  return item;
}
function openView(name, title) {
  if (quick || !now.online || now.ask) return false;
  const again = view === name;
  clearView();
  view = name;
  $("view-title").textContent = title;
  $("back-view").textContent = ["history","memory","shortlist"].includes(name) ? "Personal" : "Close";
  paint(); if (!again) fade($("private-view"), 6);
  return true;
}
function personal() {
  if (!openView("personal","PERSONAL")) return;
  row("Memory","Review recent saved facts",()=>fetchPrivate("memory"));
  row("Recent activity","Actions and background tasks this session",()=>fetchPrivate("history"));
  row("Routines","Saved actions and demonstrations",()=>{home();$("m-auto").click();});
  row("Preferences","Voice, shortcuts and motion",()=>{home();settings();});
  row("Reduce motion",still.matches ? "On in macOS" : now.settings.calm ? "On" : "Off",()=>{
    if (!still.matches) set("calm",!now.settings.calm)();
  }).disabled=still.matches;
  if (shortlist.size) row("Shortlist · "+shortlist.size,"Clears when hidden",showShortlist);
  if (lastFlight) row("Flight results","Last search in this window",()=>fares(lastFlight));
}
function fetchPrivate(section) {
  if (!openView(section,section==="memory"?"MEMORY":"RECENT ACTIVITY")) return;
  viewToken = crypto.randomUUID();
  row("Loading…");
  tell({do:"personal", section, token:viewToken});
}
function showPrivate(data) {
  if (!viewToken || data.token!==viewToken || data.section!==view || !now.online) return;
  $("view-body").replaceChildren(); fade($("view-body"));
  if (!data.items.length) row(view==="memory"?"No saved facts.":"No recent activity this session.");
  for (const item of data.items) {
    if (view==="memory") row(item);
    else row(item.label,(outcomes[item.state]||"Outcome uncertain")+(item.seconds==null?"":" · "+item.seconds+" s"),
      item.flights?.length ? ()=>fares(item.flights) : null);
  }
}
function flightRow(leg, fare, saved=false) {
  const key=JSON.stringify([leg.route,leg.date,fare]);
  const hint=()=>shortlist.has(key)?"✓ Shortlisted · Remove":"Add to shortlist";
  const button=row(fare,hint(),()=>{
    if (shortlist.has(key)) shortlist.delete(key);
    else shortlist.set(key,{leg,fare});
    if (saved) showShortlist();
    else button.querySelector("small").textContent=hint();
  });
}
function showShortlist() {
  if (!openView("shortlist","SHORTLIST")) return;
  if (!shortlist.size) row("No saved flights.");
  for (const {leg,fare} of shortlist.values()) {
    row(leg.route,leg.date+" · "+leg.source);
    flightRow(leg,fare,true);
  }
}
function fares(list) {
  if (!list?.length || !openView("flights","FLIGHT RESULTS")) return;
  lastFlight = list;
  for (const leg of list) {
    row(leg.route,[leg.date,leg.source,leg.checked ? leg.checked+" flights checked" : ""].filter(Boolean).join(" · "));
    if (leg.note) row(leg.note);
    for (const fare of leg.fares) flightRow(leg,fare);
  }
  row("Search results only","No booking made.");
}
function updateReceipts(status) {
  if (!status.receipts || quick) return;
  const fresh = receiptIds && status.receipts.filter(o=>!receiptIds.has(o.id));
  receiptIds = new Set(status.receipts.map(o=>o.id));
  if (fresh?.length && !now.ask && !view && !quick) {
    const state = outcomes[fresh[0].state] || "Outcome uncertain";
    toast("Background task · "+state+" · See Personal → Recent activity");
  }
}
$("w-personal").onclick=()=>view==="personal"?home():personal();
$("back-view").onclick=()=>["memory","history","shortlist"].includes(view)?personal():home();
$("m-home").onclick=home;
$("system-toggle").onclick=()=>{showSystem=!showSystem;column();};
$("details").onclick=()=>{
  let more; resize($("system"), () => { more=$("system").classList.toggle("more"); });
  $("details").textContent=more?"Less":"Details";
  $("details").setAttribute("aria-expanded",String(more));
};
function resetPrivate() {
  pendingAutomation = showSystem = false;
  lastFlight = null; shortlist.clear();
  clearView();
  $("menu").replaceChildren();
}

function paint() {
  const m = mode(), share = progress();
  if (core) { core.set(m==="standby" && now.tasks.length ? "executing" : m); core.progress = share ?? -1; }
  body.classList.toggle("offline", now.online === false); body.classList.toggle("online", !!now.online);
  $("online").textContent = now.online === null ? "CONNECTING" : now.online ? "ONLINE" : "OFFLINE";
  let [head, text] = WORDS[m];
  if (m === "attention" && !now.ask) [head, text] = ["ATTENTION", now.trouble];
  if (m === "executing") text = now.doing || now.demoText || "Moving something on the screen.";
  if (m === "thinking" && now.queued) text += ` ${now.queued} more waiting.`;
  if (m === "standby" && now.demo === "watching") [head, text] = ["WATCHING", now.demoText || "Watching what you do."];
  if (m === "paused" && now.demoText) text = now.demoText;
  if (m === "standby" && !now.demo && now.tasks.length) [head, text] = ["BACKGROUND TASK", now.tasks.length === 1 ? "" : `${now.tasks.length} running.`];
  if (m === "standby" && !now.tasks.length && now.muted) text = "Ready. Hands-free is off; type a command.";
  swap($("state"), m==="standby" && view && !now.tasks.length ? $("view-title").textContent : head); swap($("n-state"), head); swap($("n-text"), text);
  body.classList.toggle("needs", m === "attention"); body.classList.toggle("busy", !!now.running || now.speaking);
  $("n-bar").hidden = share === null; if (share !== null) $("n-bar").style.setProperty("--v", share);
  const tools = [];
  if (now.demo === "playing") tools.push(["PAUSE", {do: "demo", what: "pause"}], ["STOP", {do: "demo", what: "stop"}]);
  if (now.demo === "paused") tools.push(["RESUME", {do: "demo", what: "resume"}], ["STOP", {do: "demo", what: "stop"}]);
  if (now.demo === "watching") tools.push(["DONE", {do: "demo", what: "done"}]);
  if (now.running || now.queued) tools.push(["Stop & clear queue", {do:"stop"}]);
  $("n-tools").replaceChildren(...tools.map(([label, message]) => { const b = el("button", "mini", label); b.onclick = () => tell(message); return b; }));
  $("n-tasks").replaceChildren(...now.tasks.map(t => {
    const li = el("li"), s = el("span", "", t.label), b = el("button", "mini", "CANCEL");
    s.append(el("small", "", [t.state.toLowerCase().replaceAll("_", " "), t.place, t.seconds + " s"].filter(Boolean).join(" · ")));
    if (t.progress) s.append(el("small","step",t.progress));
    b.setAttribute("aria-label", "Cancel " + t.label); b.onclick = () => { b.disabled = true; tell({do: "cancel_task", id: t.id}); }; li.append(s, b); return li;
  }));
  $("m-hands").setAttribute("aria-pressed", String(!now.muted && !!now.online)); $("m-hands").lastChild.textContent = now.muted ? "Voice off" : "Voice";
  $("c-mic").setAttribute("aria-pressed", String(!now.muted && !!now.online)); $("c-mic").dataset.tip = now.muted ? "Wake word is off" : "Wake word is on: say “Jarvis”";
  $("s-mic").textContent = now.online === false ? "–" : now.muted ? "off" : now.state === "listening" ? "listening" : "wake word";
  $("w-personal").disabled = !now.online || !!now.ask;
  column();
  sendButton();
}
function progress() {                                                         // only a count that was really given: "12 of 30"
  const m = /\b(\d+) of (\d+)\b/.exec(now.demo ? now.demoText : now.tasks.length === 1 ? now.tasks[0].progress || "" : "");
  return m && +m[2] ? Math.min(1, m[1]/m[2]) : null;
}

// -- transcript ----------------------------------------------------------------------------------------
let gliding = false, replaying = false;                                          // gliding: on the way to the end, so still following it
function toEnd() {
  if (atEnd() && lines.scrollHeight - lines.scrollTop - lines.clientHeight < 1) return;
  gliding = moves() && !replaying; lines.scrollTo({top: lines.scrollHeight, behavior: gliding ? "smooth" : "instant"});
}
for (const kind of ["wheel", "mousedown", "keydown", "scrollend"]) lines.addEventListener(kind, () => { gliding = false; }, {passive: true});
const atEnd = () => lines.scrollHeight - lines.scrollTop - lines.clientHeight < 30;
let last = null;
function turn({who, text, id, via, act, bad}) {
  const stay = gliding || atEnd(), box = quick ? $("reply") : lines;
  if (quick) {
    if (who === "you") return;
    if (id !== undefined && id !== (now.running ?? now.lastId)) return;        // spoken conversations stay in the big window
    if (id === undefined) return;
    if (act) { if (!box.textContent) { box.className = "quiet"; box.textContent = text; box.hidden = false; } }
    else { if (box.className) { box.className = ""; box.textContent = ""; } box.textContent += (box.textContent ? " " : "") + text; box.hidden = false; }
    return fit();
  }
  lines.querySelector(".none")?.remove();
  if (act) {
    const line = el("div", "act" + (bad ? " bad" : ""), text), home = last && (id === undefined || last.dataset.id === String(id)) ? last : lines.querySelector(`[data-id="${CSS.escape(String(id))}"]:last-of-type`) || last;
    (home || lines).append(line); if (!replaying) fade(line);
  } else if (last && last.dataset.who === who && who === "jarvis" && last.dataset.id === String(id ?? "") && !last.dataset.over) {
    last.querySelector(".say").textContent += " " + text;
  } else {
    done();
    last = el("div", "turn " + who); last.dataset.who = who; last.dataset.id = String(id ?? "");
    const label = el("div", "label", who === "you" ? "YOU" : "JARVIS");
    if (who === "jarvis") { const b = el("button", "aloud", "READ ALOUD"), it = last; b.onclick = () => tell({do: "read", text: it.querySelector(".say").textContent}); label.append(b); }
    last.append(label, el("div", "say", text)); lines.append(last); if (!replaying) fade(last, 8);
    while (lines.children.length > 400) lines.firstChild.remove();
  }
  if (stay) toEnd(); else $("newer").hidden = false;
}
function done() { if (last) last.dataset.over = "1"; }
lines.addEventListener("scroll", () => { if (atEnd()) $("newer").hidden = true; });
$("newer").onclick = toEnd;
const empty = () => { last = null; lines.replaceChildren(el("p", "none", "What you say and type, and what Jarvis answers, appears here.")); $("newer").hidden = true; };
$("t-clear").onclick = e => menu(e.currentTarget, [{label: "Clear what is shown", note: "Jarvis still remembers the conversation.", run: () => { empty(); tell({do: "clear"}); }},
  {label: "Start a new conversation", note: "Jarvis also forgets what “it” and “the second one” meant.", run: () => { empty(); tell({do: "clear", forget: true}); }}]);
$("t-fold").onclick = () => { let f; resize($("transcript"), () => { f = $("transcript").classList.toggle("folded"); }); $("t-fold").setAttribute("aria-expanded", String(!f)); $("t-fold").dataset.tip = f ? "Expand" : "Collapse"; };

// -- the command box -----------------------------------------------------------------------------------
const past = []; let back = -1, kept = "", sentAt = 0, sentText = "";
function grow() {
  const from = input.offsetHeight; input.style.height = "auto"; input.style.height = Math.min(172, input.scrollHeight) + "px"; sendButton();
  if (quick) return fit();                                                      // its window is measured from the finished height
  const to = input.offsetHeight; if (from !== to && moves()) input.animate([{height: from + "px"}, {height: to + "px"}], {duration: 140, easing: EASE});
}
function sendButton() {
  const text = !!input.value.trim(), busy = !!now.running || now.speaking; body.classList.toggle("ready", text);
  const b = $("c-send"), what = busy && !text ? "stop" : "send";
  if (b.dataset.what !== what) { b.dataset.what = what; b.replaceChildren(icon(what)); b.dataset.tip = what === "stop" ? "Stop and clear queue (Esc)" : "Send"; b.setAttribute("aria-label", what === "stop" ? "Stop and clear queue" : "Send"); }
}
let editing = false;
function pinDraft() {
  const active = !!input.value;
  if (active !== editing) tell({do:"edit", active});
  editing = active;
}
input.addEventListener("input", () => { back = -1; pinDraft(); grow(); });
$("box").addEventListener("submit", e => { e.preventDefault(); submit(); });
function submit() {
  const text = input.value.trim(), at = performance.now();
  if (!text) { if (now.running || now.speaking) stop(); return; }
  if (!now.online) { toast("Jarvis isn't running, so nothing was sent. Your text is still here."); return; }
  if (text === sentText && at - sentAt < 800) { input.value = ""; grow(); return; }   // the same thing twice from one press
  sentAt = at; sentText = text;
  const id = crypto.randomUUID?.() || String(Date.now()) + Math.random();
  if (quick) { $("reply").hidden = true; $("reply").textContent = ""; $("reply").className = ""; now.lastId = id; }
  now.trouble = "";
  tell({do: "submit", id, text, files: now.files.map(f => f.id)});
  if (past[past.length - 1] !== text) past.push(text); if (past.length > 60) past.shift();
  back = -1; kept = ""; editing = false; input.value = ""; now.files = []; chips(); grow();
}
const stop = () => tell({do: "stop"});
$("c-send").addEventListener("click", e => { if (e.currentTarget.dataset.what === "stop") { e.preventDefault(); stop(); } });
input.addEventListener("keydown", e => {
  if (e.isComposing) return;
  if (e.key === "Enter" && !e.shiftKey && !e.altKey) { e.preventDefault(); if (!e.repeat) submit(); return; }
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown" || e.shiftKey || e.metaKey || e.altKey) return;
  const up = e.key === "ArrowUp", v = input.value, a = input.selectionStart, b = input.selectionEnd;
  if (a !== b || up && v.slice(0, a).includes("\n") || !up && v.slice(b).includes("\n")) return;    // moving inside the text
  if (back < 0 && (!up || v && a !== 0 && v.length > 0 && input.scrollHeight > 40) || !past.length) return;
  e.preventDefault(); if (back < 0) { kept = v; back = past.length; }
  back += up ? -1 : 1; if (back < 0) back = 0;
  if (back >= past.length) { back = -1; input.value = kept; } else input.value = past[back];
  pinDraft(); grow(); input.setSelectionRange(input.value.length, input.value.length);
});
input.addEventListener("paste", e => { if (!e.clipboardData.types.includes("text/plain") && [...e.clipboardData.types].some(t => t === "Files" || t.startsWith("image/"))) { e.preventDefault(); tell({do: "attach", from: "clipboard"}); } });
addEventListener("keydown", e => {
  if (e.key === "Escape") {
    e.preventDefault();
    if (!$("menu").hidden) closeMenu(); else if (view) home(); else if (now.ask) answer("no"); else if (now.running || now.speaking) stop(); else tell({do: "escape"});
  } else if (e.metaKey && e.key === "k") { e.preventDefault(); input.focus(); }
  else if (e.metaKey && e.key === ".") { e.preventDefault(); stop(); }
  else if (e.metaKey && e.key === "w") { e.preventDefault(); tell({do: "window", what: "close"}); }
  else if (e.metaKey && e.key === "m") { e.preventDefault(); tell({do: "window", what: "hide"}); }
  else if (e.metaKey && e.key === ",") { e.preventDefault(); if (!quick) settings(); }
  else if (e.metaKey && e.ctrlKey && e.key === "f") { e.preventDefault(); if (!quick) tell({do: "window", what: "full"}); }
});

// -- a yes or no ---------------------------------------------------------------------------------------
let ticking = 0;
function ask(a) {
  if (a) { closeMenu(); pendingAutomation=false; clearView(); }
  now.ask = a; $("approval").hidden = !a; clearInterval(ticking); if (!a) { paint(); return fit(); }
  $("a-q").textContent = a.question; $("a-edit").hidden = !a.fields?.some(f => f.edit); $("a-edit").textContent = "EDIT"; $("a-yes").textContent = "CONFIRM"; a.editing = false;
  $("a-fields").replaceChildren(...(a.fields || []).flatMap(f => { const d = el("dd", "", f.value); d.dataset.key = f.key; d.dataset.edit = f.edit ? "1" : ""; return [el("dt", "", f.label), d]; }));
  const tick = () => { const left = Math.max(0, Math.round((a.until - Date.now())/1000)); $("a-left").textContent = left + " s"; if (!left) { clearInterval(ticking); ask(null); } };
  ticking = setInterval(tick, 1000); tick(); paint(); fit();
}
function answer(say, change) { const a = now.ask; if (!a) return; ask(null); tell({do: "answer", nonce: a.nonce, say, change}); }
$("a-no").onclick = () => answer("no");
$("a-yes").onclick = () => {
  if (!now.ask?.editing) return answer("yes");
  const change = {}; for (const t of $("a-fields").querySelectorAll("textarea")) if (t.value.trim() !== t.dataset.was) change[t.dataset.key] = t.value.trim();
  Object.keys(change).length ? answer("change", change) : answer("yes");
};
$("a-edit").onclick = () => {
  if (now.ask.editing) return ask(now.ask);
  now.ask.editing = true; $("a-edit").textContent = "UNDO EDIT"; $("a-yes").textContent = "REVIEW CHANGE";
  for (const d of $("a-fields").querySelectorAll("dd[data-edit='1']")) { const t = el("textarea"); t.value = t.dataset.was = d.textContent; t.dataset.key = d.dataset.key; t.rows = Math.min(6, 1 + t.value.length/60 | 0); t.setAttribute("aria-label", d.dataset.key); d.replaceChildren(t); }
  $("a-fields").querySelector("textarea")?.focus(); fit();
};

// -- menus -----------------------------------------------------------------------------------------------
let opener = null;
function menu(from, items) {
  if (opener === from) return closeMenu(); closeMenu(); opener = from; from.setAttribute("aria-expanded", "true"); hideTip();
  const m = $("menu");
  m.replaceChildren(...items.filter(Boolean).map(i => {
    if (i.head) return el("h3", "", i.head);
    const b = el("button", i.danger ? "danger" : "", i.label); b.setAttribute("role", i.on === undefined ? "menuitem" : "menuitemradio"); b.disabled = !!i.off; b.tabIndex = -1;
    if (i.on !== undefined) b.setAttribute("aria-checked", String(!!i.on)); if (i.off || i.note) b.append(el("small", "", i.off || i.note));
    b.onclick = () => { closeMenu(); i.run(); }; return b;
  }));
  m.hidden = false; if (quick) fit(m.offsetHeight + 90);
  const r = from.getBoundingClientRect(), w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width/2 - w/2)) + "px";
  const above = r.top - h - 8 > 8 && !quick, top = Math.max(r.bottom, quick ? 0 : $("clock").getBoundingClientRect().bottom) + 8;   // clear of the date
  m.style.maxHeight = above || quick ? "" : innerHeight - top - 12 + "px"; m.style.top = (above ? r.top - h - 8 : top) + "px"; m.scrollTop = 0;
  m.querySelector("button:not(:disabled)")?.focus({preventScroll: true});
}
function closeMenu() { if ($("menu").hidden) return; $("menu").hidden = true; opener?.removeAttribute("aria-expanded"); opener = null; if (quick) fit(); input.focus(); }
$("menu").addEventListener("keydown", e => {
  const all = [...$("menu").querySelectorAll("button:not(:disabled)")], i = all.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); all[(i + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length]?.focus(); }
});
addEventListener("mousedown", e => { if (!$("menu").hidden && !$("menu").contains(e.target) && !opener?.contains(e.target)) closeMenu(); });
const say = text => () => { tell({do: "submit", id: crypto.randomUUID(), text, files: []}); };
const put = text => () => { input.value = text; grow(); input.focus(); };
const set = (key, value) => () => tell({do: "set", key, value});
const has = name => now.features?.[name];                                       // "" when it works, else why it doesn't
$("m-hands").onclick = $("c-mic").onclick = () => tell({do: "mute", on: !now.muted});
$("m-vision").onclick = e => menu(e.currentTarget, [
  {label: "What's on my screen?", note: "Looks at the app behind this window.", run: say("What's on my screen?")},
  {label: "Ask about a region", note: "Draw around a part of the screen.", run: say("What's this?")},
  {label: "Ask about an image…", run: () => tell({do: "attach", from: "image"})},
  {label: "Remember an image as a reference", off: has("reference") || undefined, run: () => tell({do: "attach", from: "reference"})},
  {label: "Watch for something on screen", off: has("watch") || undefined, run: put("Click this whenever it appears")}]);
$("m-auto").onclick = e => { if (opener === e.currentTarget) closeMenu(); else { pendingAutomation = true; tell({do:"automation"}); } };
function automation(a) {
  const live = now.demo === "playing" || now.demo === "paused";
  menu($("m-auto"), [
    now.demo === "watching" ? {label: "Done showing", run: () => tell({do: "demo", what: "done"})} : {label: "Show Jarvis a task", note: "It watches what you do until you say you're done.", run: say("Watch me.")},
    {head: "SAVED DEMONSTRATIONS"}, ...(a.demos.length ? a.demos.map(d => ({label: d.name, note: d.about, run: say(`Run ${d.name}`)})) : [{label: "None saved yet", off: "Show a task, then say “save this as …”.", run() {}}]),
    {head: "ROUTINES"}, ...a.routines.map(r => ({label: r.name, note: r.steps, run: say(r.say)})),
    {head: "RUNNING"}, now.demo === "playing" && {label: "Pause", run: () => tell({do: "demo", what: "pause"})}, now.demo === "paused" && {label: "Resume", run: () => tell({do: "demo", what: "resume"})},
    {label: "Stop everything", note: live || now.tasks.length || now.running ? "Playback, background tasks and the current request." : "Nothing is running now.", danger: true, run: () => tell({do: "halt"})}]);
}
$("c-add").onclick = e => menu(e.currentTarget, [
  {label: "Choose an image…", run: () => tell({do: "attach", from: "image"})}, {label: "Paste an image", run: () => tell({do: "attach", from: "clipboard"})},
  {label: "Select a screen region", run: () => tell({do: "attach", from: "region"})}, {label: "Choose a file…", note: "PDF, Word, text or code. Its text is read, never acted on.", run: () => tell({do: "attach", from: "file"})},
  {label: "Provide a visual reference", off: has("reference") || undefined, run() {}}]);
function settings() {
  const s = now.settings, m = s.mode || "hybrid";
  menu($("w-settings"), [{head: "INTERACTION"},
    {label: "Voice", note: "Wake word on; typed requests are answered aloud too.", on: m === "voice", run: set("mode", "voice")},
    {label: "Text", note: "Microphone off, nothing spoken.", on: m === "text", run: set("mode", "text")},
    {label: "Hybrid", note: "Speak and hear, or type and read.", on: m === "hybrid", run: set("mode", "hybrid")},
    {head: "QUICK COMMAND SHORTCUT"}, ...(s.shortcuts || []).map(k => ({label: k.label, note: k.taken || undefined, off: k.taken || undefined, on: k.key === s.shortcut, run: set("shortcut", k.key)})),
    {head: "WINDOW"}, {label: "Keep on top", on: !!s.top, run: set("top", !s.top)}, {label: "Less motion", note: still.matches ? "Already on in macOS." : undefined, on: !!s.calm || still.matches, run: set("calm", !s.calm)},
    {label: "Quit Jarvis", note: "Ends the assistant too, not only this window.", danger: true, run: () => tell({do: "quit"})}]);
}
$("w-settings").onclick = settings;
$("c-aloud").onclick = () => tell({do: "set", key: "aloud", value: !now.settings.aloud});
$("w-compact").onclick = () => tell({do: "window", what: "compact"});
$("w-top").onclick = () => tell({do: "set", key: "top", value: !now.settings.top});
$("w-full").onclick = () => tell({do: "window", what: "full"});
$("w-hide").onclick = () => tell({do: "window", what: "hide"});
$("w-close").onclick = () => tell({do: "window", what: "close"});
function chips() {
  const had = new Set([...$("chips").children].map(c => c.dataset.id)); $("chips").hidden = !now.files.length;
  $("chips").replaceChildren(...now.files.map(f => {
    const c = el("div", "chip"), t = el("span", "", f.name), x = el("button"); if (f.thumb) { const i = el("img"); i.src = f.thumb; i.alt = ""; c.append(i); }
    t.append(el("small", "", f.kind === "image" ? "IMAGE · TO EXPLAIN" : "FILE · TO READ")); x.append(icon("close")); x.setAttribute("aria-label", "Remove " + f.name);
    x.onclick = () => { now.files = now.files.filter(g => g !== f); tell({do: "detach", id: f.id}); chips(); }; c.append(t, x); return c;
  })); for (const [i, c] of [...$("chips").children].entries()) { c.dataset.id = now.files[i].id; if (!had.has(c.dataset.id)) fade(c, 6); }
  fit();
}

// -- small things ------------------------------------------------------------------------------------------
let tipTimer, toastTimer;
const hideTip = () => { clearTimeout(tipTimer); $("tip").hidden = true; };
addEventListener("mouseover", e => {
  const t = e.target.closest?.("[data-tip]"); hideTip(); if (!t || !$("menu").hidden) return;
  tipTimer = setTimeout(() => { const b = $("tip"), r = t.getBoundingClientRect(); b.textContent = t.dataset.tip; b.hidden = false;
    b.style.left = Math.max(6, Math.min(innerWidth - b.offsetWidth - 6, r.left + r.width/2 - b.offsetWidth/2)) + "px"; b.style.top = (r.bottom + 30 > innerHeight ? r.top - 28 : r.bottom + 6) + "px"; }, 500);
});
for (const b of document.querySelectorAll("button[data-tip]")) if (!b.textContent.trim()) b.setAttribute("aria-label", b.dataset.tip);
function toast(text) { $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $("toast").hidden = true; }, 5000); }
function clock() {
  const d = new Date(); $("time").textContent = d.toLocaleTimeString([], {hour: "numeric", minute: "2-digit", hour12: now.hour12}); $("date").textContent = d.toLocaleDateString([], {weekday: "short", month: "short", day: "numeric"});
  if (now.started) { const s = Date.now()/1000 - now.started, h = s/3600 | 0, m = s % 3600/60 | 0; $("s-up").textContent = h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`; }
}
let height = 0;
function fit(least = 0) { if (!quick) return; requestAnimationFrame(() => { const h = Math.ceil(Math.max(least, $("dock").offsetHeight + 24)); if (h !== height) { height = h; tell({do: "height", h}); } }); }
const GB = n => (n/2**30).toFixed(1);
let clockTimer = 0;

const face = window.face = {
  on(m) {
    if ("online" in m) {
      now.online = m.online;
      if (!m.online) {
        closeMenu(); resetPrivate(); receiptIds=null; ask(null); Object.assign(now, {started:0, loaded:false, latency:null, running:null, queued:0, speaking:false, doing:"", tasks:[], demo:"", moving:false, state:"asleep"});
        core?.level(0);
        for (const id of ["s-mode","s-lat","s-up","s-model","s-voice"]) $(id).textContent = "–";
      }
    }
    if (m.hello && now.online !== false) { Object.assign(now, m.hello); $("s-model").textContent = m.hello.model; $("s-model").title = m.hello.model; $("s-voice").textContent = m.hello.voice; clock(); }
    if (m.settings) { now.settings = m.settings; calm(); if(view==="personal") personal(); $("w-top").setAttribute("aria-pressed", String(!!m.settings.top)); $("c-aloud").setAttribute("aria-pressed", String(!!m.settings.aloud));
      $("c-aloud").dataset.tip = m.settings.aloud ? "Typed answers are spoken" : "Typed answers are silent"; $("t-hint").textContent = quick ? "ESC TO CLOSE" : m.settings.hint || ""; }
    if ("state" in m) { now.state = m.state; if (m.state === "asleep" && !now.running) now.doing = ""; if (m.state !== "listening") core?.level(0); }
    if ("speaking" in m) { now.speaking = m.speaking; if (!m.speaking) core?.level(0); }
    if ("level" in m) { core?.level(m.source === "voice" ? m.level*5 : m.level*14); return; }
    if ("muted" in m) now.muted = m.muted;
    if ("moving" in m) now.moving = m.moving;
    if ("demo" in m) { now.demo = ["watching", "playing", "paused"].includes(m.demo) ? m.demo : ""; now.demoText = m.text || ""; }
    if ("doing" in m) now.doing = m.doing;
    if ("queued" in m) now.queued = m.queued;
    if (m.turn) { if (m.turn.who === "you") {now.trouble = ""; if (view) clearView(); showSystem=false;} turn(m.turn); }
    if (m.request) {
      const r = m.request;
      if (r.phase === "running") { if (view) clearView(); now.running = r.id; }
      else if (r.phase !== "queued" && now.running === r.id) { now.running = null; now.doing = ""; now.lastId = r.id; done(); }
      if (quick && r.phase === "running" && !$("reply").textContent) { $("reply").className = "quiet"; $("reply").textContent = ""; }
    }
    if ("ask" in m) ask(m.ask);
    if ("trouble" in m) now.trouble = m.trouble;
    if (m.status && now.online !== false) { updateReceipts(m.status); Object.assign(now, m.status); $("s-mode").textContent = now.loaded ? "on this Mac" : "local, unloaded"; $("s-lat").textContent = now.latency == null ? "–" : now.latency < 10 ? now.latency.toFixed(2) + " s" : Math.round(now.latency) + " s"; }
    if (m.stats) {
      const s = m.stats;
      if (s.cpu == null) { clearInterval(counts.get($("s-cpu"))?.timer); counts.delete($("s-cpu")); $("s-cpu").textContent="–"; $("b-cpu").style.removeProperty("--v"); }
      if (s.own == null) $("s-own").textContent="–";
      if (s.cpu != null) { count($("s-cpu"), Math.round(s.cpu), n => { $("s-cpu").textContent = n + "%"; }); $("b-cpu").style.setProperty("--v", s.cpu/100); }
      if (s.total) count($("s-mem"), Math.round(100*s.used/s.total), n => { $("s-mem").dataset.share = n + "%"; }); else $("s-mem").dataset.share = "–";
      $("s-mem").textContent = `${GB(s.used)} / ${GB(s.total)} GB`; $("b-mem").style.setProperty("--v", s.used/s.total);
      $("s-power").textContent = s.battery == null ? "–" : `${s.battery}% ${s.ac ? "· AC" : "· battery"}`; if (s.own != null) $("s-own").textContent = `${s.ownCpu == null ? "–" : s.ownCpu.toFixed(1)}% CPU · ${s.own >= 1e9 ? GB(s.own) + " GB" : Math.round(s.own/2**20) + " MB"}`;
      if (core) core.saving = s.battery != null && !s.ac; clock();
    }
    if (m.target) {
      const t=m.target, title=[t.app,t.title].filter(Boolean).join(" · ");
      const prefix=t.changed ? "Window changed · Review" : t.available===false ? "Window unavailable" : "Active window";
      $("target").classList.toggle("changed",!!t.changed);
      swap($("t-app"), [prefix,title].filter(Boolean).join(" · "));
      $("t-app").title=$("t-app").textContent;
      $("n-target").textContent=$("t-app").textContent;
    }
    if (m.personal) showPrivate(m.personal);
    if (!quick && m.flights && !now.ask && now.online) {
      lastFlight=m.flights;
      if (!view) fares(lastFlight);
    }
    if (m.files) { now.files = m.files; chips(); }
    if (m.automation && pendingAutomation && !now.ask) { pendingAutomation=false; automation(m.automation); }
    if (m.toast) toast(m.toast);
    if (m.replay) { empty(); replaying = true; for (const t of m.replay) turn(t); done(); toEnd(); replaying = false; }
    if (m.draft !== undefined) { input.value = m.draft; pinDraft(); sentText = ""; grow(); }
    if (m.reset) { $("reply").hidden = true; $("reply").textContent = ""; fit(); }
    paint();
  },
  draft: () => input.value,
  show() { build(); core?.start(); clock(); clearInterval(clockTimer); clockTimer = setInterval(clock, 10000); input.focus(); if (quick) { height = 0; fit(); } },
  hide() { core?.stop(); clearInterval(clockTimer); hideTip(); closeMenu(); resetPrivate(); },
  release() { this.hide(); core?.release(); core = null; },
  focus() { input.focus(); },
};
addEventListener("resize", () => core?.resize());
document.addEventListener("mousedown", e => { if (e.target.closest(".drag") || e.target === $("core") || e.target === body) tell({do: "drag"}); });
empty(); sendButton(); body.classList.remove("booting"); tell({do: "ready"});

if (!quick) {
  const clearance = () => {
    const bottom = atEnd(), dock = $("dock").getBoundingClientRect();
    const max = Math.ceil(innerHeight - dock.top + $("right").offsetTop + 15);
    body.style.setProperty("--clearance", Math.min(max,innerHeight-92)+"px");
    body.classList.toggle("expanded", dock.top < $("modes").getBoundingClientRect().bottom+7);
    if (bottom) lines.scrollTop = lines.scrollHeight;
  };
  new ResizeObserver(clearance).observe($("dock"));
  addEventListener("resize",clearance);
}
