#!/bin/bash
# all.sh <公開檔資料夾> <現有 129 欄特徵表資料夾（feat.<季>.csv、label.<季>.csv）> <新工作資料夾> [python]
# 2011 起逐季核對場次同重砌 → 貼三組特徵 → 截止日核對 → 打兩包上載檔。唔會練模型、唔會判。
# 任何一季常規賽剔場 >3% 會成季停；剔咗邊場同原因睇 <工作夾>/agg/games.<季>.csv。
set -euo pipefail
SRC=$1 OLD=$2 W=$3 PY=${4:-python3} HERE=$(cd "$(dirname "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
[ ! -e "$W/up_a" ] && [ ! -e "$W/up_b" ] || { echo "$W 已有上載包，要用新工作資料夾" >&2; exit 1; }
mkdir -p "$W"
# 先由最新季倒數核對；舊底表污染未解決，選季入口會明確停機。
"$PY" "$HERE/deep.py" --select "$SRC" "$W/agg" | tee "$W/selection.txt"
