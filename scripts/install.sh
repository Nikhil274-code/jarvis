#!/bin/zsh
# Set up Jarvis and start it automatically at login.
#   scripts/install.sh            install deps + models, then start the background agent
#   scripts/install.sh --no-start install deps + models only
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.jarvis.agent"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
cd "$PROJECT"

command -v uv >/dev/null || { echo "uv is not installed: https://docs.astral.sh/uv/"; exit 1; }

echo "==> Installing Python packages"
uv sync

echo "==> Downloading models (skipped if already present)"
uv run scripts/download_models.py
uv run python - <<'EOF'
import yaml
from huggingface_hub import snapshot_download
cfg = yaml.safe_load(open("config.yaml"))
repos = [cfg["stt"]["model"], cfg["brain"]["model"]]
if cfg["voice"]["engine"] == "kokoro":
    repos.append(cfg["voice"]["kokoro_model"])
for repo in repos:
    print(f"   {repo}: {snapshot_download(repo)}")
EOF

echo "==> Building Jarvis.app"
uv run scripts/build_app.py
APP="$HOME/Applications/Jarvis.app"
LOGS="$HOME/Library/Logs/Jarvis"

mkdir -p logs
[[ "${1:-}" == "--no-start" ]] && { echo "Installed. Start by hand with: uv run python -m jarvis"; exit 0; }

echo "==> Installing login agent at $PLIST"
mkdir -p "$HOME/Library/LaunchAgents"
mkdir -p "$LOGS"
sed -e "s|__APP__|$APP|g" -e "s|__LOGS__|$LOGS|g" launchd/$LABEL.plist > "$PLIST"
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo
echo "Jarvis is running in the background and will start at every login."
echo "Log: $LOGS/jarvis.log      Stop/remove: scripts/uninstall.sh"
echo "The first time, macOS asks to let Jarvis use the Desktop folder (where this project lives),"
echo "the microphone, Calendar and Contacts; click Allow."
echo "Screen Recording is switched on in System Settings > Privacy & Security; after that, quit Jarvis"
echo "from its menu-bar icon and open Jarvis from your Applications folder."
