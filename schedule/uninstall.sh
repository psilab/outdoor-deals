#!/bin/zsh
# Removes the daily launchd job. Prices and digests stay on disk.
set -euo pipefail

LABEL="nz.outdoor-deals.daily"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Removed $LABEL"
