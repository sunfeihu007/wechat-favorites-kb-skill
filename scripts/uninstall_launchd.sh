#!/usr/bin/env bash
set -euo pipefail

LABEL="${WXFAV_LAUNCHD_LABEL:-com.wechat-favorites-kb.sync}"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"

launchctl bootout "gui/$UID" "$PLIST" 2>/dev/null || true
rm -f "$PLIST"

echo "Uninstalled LaunchAgent: $LABEL"
