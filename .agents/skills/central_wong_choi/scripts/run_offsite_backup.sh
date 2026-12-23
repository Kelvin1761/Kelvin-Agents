#!/bin/zsh
# 異地加密備份（系統升級第 2 項）：每日 run；星期日（悉尼）再做還原演練。失敗推 primary Telegram。
set -u
# launchd PATH 冇 Homebrew：zstd／rclone 喺 /opt/homebrew/bin（2026-11-26 起連續 4 晚 zstd: command not found）
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOT="${0:A:h:h:h:h:h}"
cd "$ROOT" || exit 2
print -r -- "== $(date '+%F %T') offsite backup"
PY="$("$ROOT/.agents/scripts/wc_python.sh" offsite-backup 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
"$PY" .agents/scripts/offsite_backup.py run --notify || exit $?
if [ "$(date +%u)" = "7" ]; then
  print -r -- "== $(date '+%F %T') restore drill"
  "$PY" .agents/scripts/offsite_backup.py drill --groups 3 --notify || exit $?
fi
