# Importing the modules registers their tools.
from jarvis.tools import (activity, apps, checkup, mac_history, day_plan, briefing, calc, college, rules_tools, study_tools, exams, snippets, phone_alert, youtube_subs, deadlines, downloads, finder, meetings, movies, planner, profile, workspace, screenshots, sheets, terminal, notes, pages, past, places, routines, events, files, flights, hold, media, memory_tools, messaging, screen, shell, system,  # noqa: F401
                          prices, repeat, research, stocks, timers, ui_control, use_item, web, whatsapp, windows, elsewhere)
from jarvis.tools.registry import TOOLS, ToolResult, schemas  # noqa: F401
from jarvis import dictation, form_mode, lecture  # noqa: F401,E402  (register start_dictation and start_form_mode; they need the tools above)
