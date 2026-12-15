#!/bin/zsh
# Installs a launchd job that runs the tracker once a day.
# Usage: schedule/install.sh [hour] [minute]     (default 07:30)
set -euo pipefail

ROOT="${0:A:h:h}"
LABEL="nz.outdoor-deals.daily"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
HOUR="${1:-7}"
MINUTE="${2:-30}"

mkdir -p "$ROOT/data" "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string><string>-m</string><string>deals</string><string>run</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>$HOUR</integer><key>Minute</key><integer>$MINUTE</integer></dict>
  <key>StandardOutPath</key><string>$ROOT/data/run.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/run.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
printf 'Installed %s: daily at %02d:%02d. Log: %s/data/run.log\n' "$LABEL" "$HOUR" "$MINUTE" "$ROOT"
