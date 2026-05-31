#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="${WXFAV_LAUNCHD_LABEL:-com.wechat-favorites-kb.sync}"
HOUR="${WXFAV_LAUNCHD_HOUR:-2}"
MINUTE="${WXFAV_LAUNCHD_MINUTE:-30}"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"

mkdir -p "$HOME/Library/LaunchAgents" "$ROOT_DIR/logs"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${ROOT_DIR}/scripts/wxfav-nightly.sh</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${ROOT_DIR}</string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>${HOUR}</integer>
    <key>Minute</key>
    <integer>${MINUTE}</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${ROOT_DIR}/logs/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${ROOT_DIR}/logs/launchd.err.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
PLIST

launchctl bootout "gui/$UID" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$UID" "$PLIST"
launchctl enable "gui/$UID/${LABEL}"

echo "Installed LaunchAgent: $PLIST"
echo "Label: $LABEL"
echo "Schedule: ${HOUR}:$(printf '%02d' "$MINUTE") daily"
echo "Logs:"
echo "  $ROOT_DIR/logs/wxfav-nightly.log"
echo "  $ROOT_DIR/logs/launchd.out.log"
echo "  $ROOT_DIR/logs/launchd.err.log"
echo "Run now:"
echo "  launchctl kickstart -k gui/$UID/${LABEL}"
