#!/bin/zsh
# 每日數據健康總檢（每朝 07:45 悉尼，launchd；Kelvin 2026-11-30）。新 ❌ 先推 primary，同一件事唔重覆報。
set -u

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8

: "${WONGCHOI_CONTROL_STATE_ROOT:=$HOME/WongChoiData/WongChoiControl}"
export WONGCHOI_CONTROL_STATE_ROOT

[ -f "$HOME/.wongchoi_notify.env" ] && source "$HOME/.wongchoi_notify.env"

cd "$PROJECT_ROOT"
# 開工前追上 origin/main（每個排程 wrapper 都要；失敗唔阻開工）
PY="$("$PROJECT_ROOT/.agents/scripts/wc_python.sh" data-health 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
"$PY" "$PROJECT_ROOT/.agents/scripts/wongchoi_self_update.py" "$PROJECT_ROOT" || true
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') data health"
"$PY" "$PROJECT_ROOT/.agents/scripts/data_health_daily.py" --write --telegram
rc=$?
# 1 = 搵到問題（設計如此，已寫 latest.json、已推 Telegram）；其他非 0 = 檢查本身崩潰 → 原樣傳畀 launchd／job_freshness
[ "$rc" -eq 1 ] && exit 0
exit "$rc"
