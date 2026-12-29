#!/bin/zsh
# Colab 研究隊列（每 30 分鐘，launchd）：有工自動上 Colab，冇工即走。冇單日上限；餘額 20 點保留由 colab_queue.py 守。
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8

: "${WONGCHOI_CONTROL_STATE_ROOT:=$HOME/WongChoiData/WongChoiControl}"
export WONGCHOI_CONTROL_STATE_ROOT

[ -f "$HOME/.wongchoi_notify.env" ] && source "$HOME/.wongchoi_notify.env"

cd "$PROJECT_ROOT"
# 開工前追上 origin/main（每個排程 wrapper 都要；失敗唔阻開工）
PY="$("$PROJECT_ROOT/.agents/scripts/wc_python.sh" colab-queue 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
"$PY" "$PROJECT_ROOT/.agents/scripts/wongchoi_self_update.py" "$PROJECT_ROOT" || true
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') colab queue"
# 每日揀一個香港馬維度入隊（一日一單，行完一轉自動停）；出錯會自己通知，唔阻隊列開工
"$PY" "$PROJECT_ROOT/.agents/skills/shared_wong_choi/dimension_daily.py" || true
# 每週輪值：10 點後出當日主角嘅成績單（一日一次，K185）
"$PY" "$PROJECT_ROOT/.agents/scripts/weekly_scorecard.py" || true
queue_status=0
"$PY" "$PROJECT_ROOT/.agents/scripts/colab_queue.py" tick || queue_status=$?
# 隊列空咗就開 colab_backlog.json 已登記、未開嘅確認題目（K220）；出錯自己通知，唔改隊列退出碼
"$PY" "$PROJECT_ROOT/.agents/scripts/research_supply.py" || true
# 長單由原 worker 收尾。換版或三小時交棒時，即刻用新程序重入每日派題。
if (( queue_status == 75 )); then exec /bin/zsh "$0"; fi
exit $queue_status
