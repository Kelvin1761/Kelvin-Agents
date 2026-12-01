#!/bin/zsh
# 旺財每晚 ROI 總結（launchd 22:30 + 23:45 悉尼）—— 每日只發一條俾 Kelvin + Heison。
# 正常由 AU 晚更結算完觸發（au_daily_schedule.push_roi_board）。呢個 job 係後備：
#   22:30 只喺當日冇 AU 賽事先發；23:45 今日仲未發就發（AU 結算出事嘅保險）。
# 唔重新計數 —— 數字由各旺財自己結算嗰陣寫入（wongchoi_roi.py）。
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"

: "${WONGCHOI_CONTROL_STATE_ROOT:=$HOME/WongChoiData/WongChoiControl}"
export WONGCHOI_CONTROL_STATE_ROOT

[ -f "$HOME/.wongchoi_notify.env" ] && source "$HOME/.wongchoi_notify.env"

cd "$PROJECT_ROOT"
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') ROI summary"
FLAGS=(--summary)
if [ "$(date +%H)" -lt 23 ]; then
  FLAGS+=(--if-no-au-races)
fi
exec /usr/bin/python3 "$PROJECT_ROOT/.agents/skills/shared_racing/scripts/wongchoi_roi.py" "${FLAGS[@]}"
