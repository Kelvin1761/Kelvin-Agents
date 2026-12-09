#!/bin/zsh
# 安裝 plist；須由負責人另外啟動。launchd 日程使用系統時區。
set -eu
SKILL_DIR="${0:A:h}"
PROJECT_ROOT="${SKILL_DIR:h:h:h}"
LOG_DIR="${WONGCHOI_CONTROL_STATE_ROOT:-$HOME/WongChoiData/WongChoiControl}/logs"
LABEL="com.antigravity.central-wong-choi.problem-board"
TZ_NAME="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')"
if [ "$TZ_NAME" != "Australia/Sydney" ]; then
  print -r -- "本機時區係 ${TZ_NAME}，唔係 Australia/Sydney；拒絕安裝。" >&2
  exit 1
fi
mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
/usr/bin/python3 - "$SKILL_DIR/launchd/$LABEL.plist.template" "$HOME/Library/LaunchAgents/$LABEL.plist" "$PROJECT_ROOT" "$LOG_DIR" <<'PY'
import plistlib, sys
from pathlib import Path
src, dest, project, logs = sys.argv[1:]
s = Path(src).read_text()
from xml.sax.saxutils import escape
s = s.replace('__PROJECT_ROOT__', escape(project)).replace('__LOG_DIR__', escape(logs))
plistlib.loads(s.encode())
Path(dest).write_text(s)
PY
chmod 644 "$HOME/Library/LaunchAgents/$LABEL.plist"
print -r -- "已寫入 plist；未啟動。排程為悉尼時間每日 09:30。"
