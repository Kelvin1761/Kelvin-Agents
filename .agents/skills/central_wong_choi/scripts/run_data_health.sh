#!/bin/zsh
# 每日數據健康總檢（每朝 07:45 悉尼，launchd；Kelvin 2026-11-30）。新 ❌ 先推 primary，同一件事唔重覆報。
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"

: "${WONGCHOI_CONTROL_STATE_ROOT:=$HOME/WongChoiData/WongChoiControl}"
export WONGCHOI_CONTROL_STATE_ROOT

[ -f "$HOME/.wongchoi_notify.env" ] && source "$HOME/.wongchoi_notify.env"

cd "$PROJECT_ROOT"
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') data health"
/usr/bin/python3 "$PROJECT_ROOT/.agents/scripts/data_health_daily.py" --write --telegram || true   # 搵到問題 = exit 1，唔係 job 壞
