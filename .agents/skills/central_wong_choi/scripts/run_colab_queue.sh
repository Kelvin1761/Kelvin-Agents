#!/bin/zsh
# Colab 研究隊列（每 30 分鐘，launchd）：有工自動上 Colab，冇工即走。單日 12 點上限、餘額 20 點保留由 colab_queue.py 守。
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
exec "$PY" "$PROJECT_ROOT/.agents/scripts/colab_queue.py" tick
