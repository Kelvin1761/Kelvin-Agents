#!/bin/bash
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEST_DIR="$HOME/Library/LaunchAgents"
mkdir -p "$DEST_DIR" "$SCRIPT_DIR/logs"
sed -e "s|__RUNNER__|$SCRIPT_DIR/run_nba_bet_return.sh|g" -e "s|__LOG_DIR__|$SCRIPT_DIR/logs|g" \
  "$SCRIPT_DIR/bet_return.plist.template" > "$DEST_DIR/com.antigravity.nba-wong-choi.bet-return.plist"
chmod 644 "$DEST_DIR/com.antigravity.nba-wong-choi.bet-return.plist"
echo 'Template installed; bootstrap separately.'
