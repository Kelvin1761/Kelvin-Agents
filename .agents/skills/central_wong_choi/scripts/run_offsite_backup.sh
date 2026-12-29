#!/bin/zsh
# 異地加密備份（系統升級第 2 項）：每日 run；星期日（悉尼）再做還原演練。失敗推 primary Telegram。
set -u
# launchd PATH 冇 Homebrew：zstd／rclone 喺 /opt/homebrew/bin（2026-11-26 起連續 4 晚 zstd: command not found）
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOT="${0:A:h:h:h:h:h}"
cd "$ROOT" || exit 2
print -r -- "== $(date '+%F %T') offsite backup"
PY="$("$ROOT/.agents/scripts/wc_python.sh" offsite-backup 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
"$PY" .agents/scripts/offsite_backup.py run --notify
RUN_RC=$?
# I477：備份未完全成功（例如有資料夾讀唔到）星期日都照做演練 —— 演練嘅係遠端最新一代，
# 報告標明 backup_incomplete；最後照用備份嘅退出碼，失敗唔會被演練成功遮住。
if [ "${WC_OFFSITE_WEEKDAY:-$(date +%u)}" = "7" ]; then
  print -r -- "== $(date '+%F %T') restore drill"
  DRILL_ARGS=(--groups 3 --notify)
  if [ "$RUN_RC" -ne 0 ]; then
    print -r -- "⚠️ 今次備份未完全成功（exit $RUN_RC），照做可做嘅還原演練：驗嘅係遠端最新一代，未必包今次漏咗嘅資料"
    DRILL_ARGS+=(--backup-incomplete)
  fi
  "$PY" .agents/scripts/offsite_backup.py drill "${DRILL_ARGS[@]}" || exit $?
fi
exit "$RUN_RC"
