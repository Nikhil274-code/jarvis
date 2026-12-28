"""Two-stage tool choice. Gemma, shown all ~115 tools at once, mixed them up ("call Kabir" got add_contact, a
month's weather got today's forecast). First it names the area a request belongs to, from a short list, then
it chooses among that area's ~10 tools only. Each area's tool list is a fixed prompt prefix, read once and kept
(jarvis/brain/gemma_mlx.py), so the second step costs no more than one step did.
"""

import re

AREAS = {
    "apps": ("open, quit, switch to or list apps; put windows side by side, left or right half, thirds, fit them to the screen; switch desktops; workspaces and routines "
             "like work mode or good night; time spent in an app",
             ["open_app", "open_chrome_profile", "quit_app", "get_frontmost_app", "list_running_apps", "arrange_window", "switch_desktop",
              "save_workspace", "restore_workspace", "run_routine", "time_spent", "remind_when_open", "open_url"]),
    "typing": ("type, delete or write text in the app in front or a named app; write code; press, hold down or repeat keys (also in a game); click, scroll the "
               "window; dictation; fill a form; put one of the user's own saved details (their phone or mobile number, email, name, city, college) in a box; copy and paste, the clipboard and what was copied earlier; when Jarvis "
               "just asked what to type, the request is the text itself",
               ["type_text", "type_in_app", "delete_typed_text", "write_code", "create_file", "press_keys", "hold_keys", "repeat_input",
                "stop_repeating", "click", "scroll", "list_controls", "start_dictation", "start_form_mode",
                "fill_my_details", "submit_form", "choose_email", "change_detail", "clear_detail", "undo_detail", "copy_selection", "get_clipboard", "set_clipboard", "clipboard_history",
                "paste_earlier_copy", "delete_snippet"]),
    "messages": ("WhatsApp: open a chat, type, change, send, call, delete a sent message, read or catch up on chats; "
                 "what a person the user names said or wrote (not a message on the screen now); email; send a file to the phone; call me / alert me on my phone (an urgent phone notification)",
                 ["open_chat", "message_chat", "type_chat_message", "send_chat_message", "clear_chat_message",
                  "call_chat", "end_call", "delete_sent_message", "check_whatsapp", "catch_up_chat", "send_file_chat",
                  "send_to_phone", "send_email", "alert_me", "phone_alert_setup", "phone_control_on", "phone_control_off", "youtube_today", "youtube_subscribers", "stop_youtube_alerts", "start_youtube_report"]),
    "screen": ("what's on the screen or in front of the user: this or that question, message, page, point or answer "
               "shown, reading out what an app shows; something circled; code errors on screen and fixing them; "
               "screenshots; a spreadsheet or document that's open",
               ["look_at_screen", "circle_screen", "fix_code", "explain_error", "find_screenshot", "ask_sheet",
                "read_document", "list_controls", "get_frontmost_app", "scroll", "click"]),
    "web": ("look something up or check the internet: web search, news, facts that change, who won or holds something (a match, a cup, an award, a record), which is best, ratings, comparisons, the usual weather of a "
            "month or place, shopping, opening a website, a search result or a new browser tab, saved pages",
            ["web_search", "search_news", "research_web", "rank_results", "open_result", "browser_search", "browser_back", "read_opened_pages",
             "browser_new_tab", "open_url", "open_on_site", "save_page", "find_saved_page", "get_weather"]),
    "weather": ("today's or this week's weather forecast",
                ["get_weather", "research_web"]),
    "going_out": ("flights and trips, movie show times and tickets, distance or directions to a place, "
                  "the home address",
                  ["find_flights", "rank_flights", "movie_showtimes", "distance_from_home", "directions_from_home",
                   "set_home_address", "open_result", "research_web"]),
    "money": ("watch or check a stock or a product's price, stock baselines, arithmetic, costs and savings",
              ["watch_stock", "set_stock_baseline", "check_stocks", "stop_watching_stock", "watch_price",
               "check_watched_prices", "stop_watching_price", "calculate"]),
    "automation": ("automatic rules that run on their own: 'whenever I open X, do Y', 'every day at 9 do Y', 'when I plug "
                   "in the charger / the battery drops / I join a Wi-Fi, do Y'; listing or deleting those rules; study mode "
                   "(start/stop studying) and closing a distracting site like YouTube",
                   ["add_rule", "list_rules", "delete_rule", "start_study", "stop_study", "close_distraction"]),
    "time": ("timers, alarms, reminders, the calendar and events, deadlines, what's due, planning the evening or day, exams and what to revise, the daily briefing, "
             "joining a meeting",
             ["set_timer", "set_alarm", "list_timers", "cancel_timer", "set_reminder", "finish_reminder", "get_events", "add_event",
              "add_deadline", "add_screen_event", "whats_due", "plan_day", "add_day_plan", "daily_briefing", "join_meeting",
              "add_exam", "list_exams", "what_to_revise", "remove_exam"]),
    "mac": ("volume, brightness, dark mode, battery, lock the Mac, sleep the display, music: playing, stopping, playing a song again, which song is on and who sings it, "
            "how much memory (RAM) or CPU apps use, Jarvis's own code and logs, running a shell command or script",
            ["set_volume", "get_battery", "brighten_screen", "dim_screen", "set_brightness", "get_brightness",
             "toggle_dark_mode", "sleep_display", "lock_screen", "memory_use", "media_control", "play_song_number", "now_playing", "run_shell", "run_applescript",
             "run_file", "run_and_fix"]),
    "trouble": ("something wrong with this Mac, now or earlier, and what is behind it: battery draining or dropping, hot, loud, slow, lagging, freezing, "
                "crashing, flickering, restarted by itself, what used the power or what crashed earlier or while the user was away, pages or videos not loading, bad internet",
                ["mac_checkup", "mac_history"]),
    "files": ("find, open or read files and documents; downloads folder clean-up; filing college work into subject "
              "folders; notes; recording a lecture",
              ["read_file", "find_files", "open_path", "find_document", "read_found", "create_file", "clean_downloads",
               "undo_downloads_cleanup", "file_college_work", "undo_college_filing", "create_note", "note_to_self", "read_notes", "start_recording",
               "stop_recording", "read_lecture_notes"]),
    # Offered only while a list is live: shown always, it moved ordinary requests ("can you skip?") to the wrong area.
    "found": ("open, read, show or save to the notes one of the things listed under 'Found lately', pointed at in any way: its "
              "number or place, its name, site, kind, price or folder; only when there is such a list",
              ["use_item", "note_to_self", "read_found"]),
    # Never among the areas the model picks from: a request that names another desktop, screen or window goes straight here (jarvis/spaces.py).
    "elsewhere": ("work in a window on another desktop or screen while the user stays where they are",
                  ["there_cannot", "there_web", "there_open", "there_read", "there_add", "there_folder", "there_run", "there_move", "there_show", "there_list", "there_tasks",
                   "set_volume", "media_control", "set_timer", "set_reminder"]),
    "memory": ("remember or forget a fact about the user; going through what Jarvis got right or wrong, so that it learns; what the user and Jarvis said or did on an earlier day (not what the Mac itself went through: trouble; not the clipboard, "
               "not the screen, not what someone else wrote: messages)",
               ["remember", "forget", "search_past", "note_to_self", "review_lessons"]),
    "chat": ("talk, opinions, jokes, stories, general knowledge that doesn't change, the current time or date, questions about Jarvis "
             "itself, thanks, greetings", []),
}

AREA_PROMPT = """You sort requests to Jarvis, a voice assistant on a Mac, into areas. The areas:
{areas}
Reply with the one area the request belongs to; if it clearly needs two (open an app and type in it), both,
separated by a comma. Only area names, nothing else. Use the conversation to understand short follow-ups ("try
again", "do it", "the second one", "yes")."""

NAMES_RE = re.compile(r"[a-z_]+")


def area_prompt(found: bool = False) -> str:
    return AREA_PROMPT.format(areas="\n".join(f"- {name}: {about}" for name, (about, _) in AREAS.items()
                                              if name != "elsewhere" and (found or name != "found")))


def parse(reply: str) -> list[str]:
    """Area names in the reply, in order, known ones only, at most two."""
    found = [w for w in NAMES_RE.findall(reply.lower()) if w in AREAS and w != "elsewhere"]
    if not found:  # "battery" for mac: the area with a tool named after it, or one that mentions it
        for word in re.findall(r"[a-z]{4,}", reply.lower())[:2]:
            found += ([name for name, (_, tools) in AREAS.items() if name != "elsewhere" and any(word in t.split("_") for t in tools)]
                      or [name for name, (about, _) in AREAS.items() if re.search(rf"\b{word}", about)])[:1]
    return list(dict.fromkeys(found))[:2]


_LEAD_RE = re.compile(r"^\W*(?:(?:yes|yeah|no|ok(?:ay)?|please|just|now|then|so|and|well|jarvis|go ahead)\b\W*)*", re.I)
_DO_THAT_RE = re.compile(r"(?:do|try|finish|redo|repeat|fix|change|correct)\W+(?:it|that|this|so|them|again)\b(?:\W+(?:again|now|then|please|for me|jarvis))*\W*$|again\W*$", re.I)


_NOTHING_NAMED = set("it that this them those all everything again now please for me jarvis".split())


def continues(said: str, before: list[str], areas: list[str] = ()) -> bool:
    """A short order without a subject of its own, or one that is just what a tool of the area before does ("Delete." after typing), goes on with what
    came before it. The model sorted these under small talk, where there is nothing to do them with, or under what is wrong with the Mac (26 December).
    areas: what the model says; a thing named along with the verb ("Delete the note") leaves it to that when it has such a tool."""
    rest = _LEAD_RE.sub("", said)
    words = re.findall(r"[a-z']+", rest.lower())
    if not set(before) - {"chat", "memory"} or len(words) > 4 or said.rstrip().endswith("?"):
        return False
    does = lambda where: bool(words) and any(words[0] in t.split("_") for a in where if a not in ("chat", "memory") for t in AREAS[a][1])
    return bool(_DO_THAT_RE.match(rest)) or does(before) and (not does(areas) or not set(words[1:]) - _NOTHING_NAMED)


def tools_for(areas: list[str], available: set[str]) -> list[str]:
    names = [t for a in areas for t in AREAS[a][1]]
    return [t for t in dict.fromkeys(names) if t in available]


def area_of(tool: str) -> str:
    return next((name for name, (_, tools) in AREAS.items() if tool in tools), "chat")
