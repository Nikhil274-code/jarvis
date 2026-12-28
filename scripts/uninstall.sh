#!/bin/zsh
# Stop Jarvis, remove the login agent and Jarvis.app. Leaves the project folder and models alone.
set -uo pipefail
LABEL="com.jarvis.agent"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "Stopped Jarvis." || echo "Jarvis was not running."
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist" && echo "Removed login agent."
rm -rf "$HOME/Applications/Jarvis.app" && echo "Removed Jarvis.app."
