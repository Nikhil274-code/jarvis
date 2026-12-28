# Jarvis

A voice and text assistant for the Mac. The AI models run on the laptop itself: speech recognition, the language model and the voice all work without a cloud AI service.

Say "Hey Jarvis" or type a command. It can open and arrange apps, work inside windows, fill in forms, answer questions, look things up, set reminders, and learn a task by watching you do it once.

![The Jarvis window](docs/window.png)

## What it does

- **Voice:** wake word, speech recognition, spoken replies and follow-up questions
- **Desktop window:** typed commands, conversation, live system readings, and a quick command box behind a global shortcut
- **Mac control:** apps, windows, desktops, media, brightness, clicking, scrolling and typing
- **Lookups:** web search, weather, news, routes, flights, stocks and calendar
- **Demonstrations:** show it a task once and it repeats it, adapting when buttons move
- **Background tasks, routines and reminders**
- **Memory:** facts, preferences and corrections, stored only on the Mac

## Privacy and approvals

Personal data, logs and models stay in local folders that this repository ignores. Lookups go to the web service they need, and phone alerts (optional) go through ntfy.

Clear, complete orders run straight away. Actions that are risky or uncertain, or that come after reading text someone else wrote, ask for a yes first.

## Requirements

- A Mac with Apple silicon and a recent macOS (developed on macOS 27)
- Python 3.14 and [uv](https://docs.astral.sh/uv/)
- Several GB of free space for the models

## Setup

```bash
git clone https://github.com/Nikhil274-code/jarvis.git
cd jarvis
uv sync
uv run scripts/download_models.py     # wake-word files
uv run python -m jarvis --text        # try it by typing
uv run python -m jarvis               # voice mode
```

`scripts/install.sh` builds `Jarvis.app` and starts it at login; `scripts/uninstall.sh` removes it. macOS asks for Microphone, Accessibility and Screen Recording access when they are needed.

Settings such as your city, home airport, routines and voice are in `config.yaml`. Until it is trained on your voice, the wake word is "Hey Jarvis", said by anyone. To make it a plain "Jarvis" in your voice only, run `uv run scripts/train_my_voice.py`; it takes about three minutes.

## How it works

| Stage | What | Where |
|---|---|---|
| Wake word | openWakeWord with an optional check for your voice | `jarvis/audio/wakeword.py` |
| Speech to text | Whisper large-v3-turbo on MLX | `jarvis/audio/stt.py` |
| Understanding | Gemma 4 E4B (4-bit) on MLX, with fast paths for simple commands | `jarvis/agent.py`, `jarvis/router.py` |
| Tools | Mac actions and lookups, behind an approval step | `jarvis/tools/`, `jarvis/approval.py` |
| Voice | Kokoro-82M, with macOS speech as the fallback | `jarvis/voice/` |
| Window | Native macOS panel with a WebGL core | `jarvis/ui/` |
| Demonstrations | Recording and adaptive replay | `jarvis/demo/` |

More detail: [assistant features](docs/assistant.md), [other desktops](docs/DESKTOPS.md), [watching the screen](docs/WATCH.md), [picture references](docs/REFERENCES.md).

## Tests

Each file in `tests/` runs on its own, for example:

```bash
uv run python -m tests.console
uv run python -m tests.hardening
```

Some tests need the models or macOS permissions.

## Status

A personal project in active development, built and tested on one Mac. Expect rough edges elsewhere.

## License

[MIT](LICENSE)
