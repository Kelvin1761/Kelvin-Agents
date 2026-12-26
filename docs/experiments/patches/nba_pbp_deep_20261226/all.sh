#!/bin/bash
# all.sh <公開檔資料夾> <現有 129 欄特徵表資料夾（feat.<季>.csv、label.<季>.csv）> <新工作資料夾> [python]
# 2011 起逐季核對場次同重砌 → 貼三組特徵 → 截止日核對 → 打兩包上載檔。唔會練模型、唔會判。
# 任何一季常規賽剔場 >3% 會成季停；剔咗邊場同原因睇 <工作夾>/agg/games.<季>.csv。
set -euo pipefail
SRC=$1 OLD=$2 W=$3 PY=${4:-python3} HERE=$(cd "$(dirname "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
[ ! -e "$W/up_a" ] && [ ! -e "$W/up_b" ] || { echo "$W 已有上載包，要用新工作資料夾" >&2; exit 1; }
mkdir -p "$W"
"$PY" "$HERE/deep.py" --quality "$SRC" $(seq 2011 2026) | tee "$W/quality.txt"      # 逐季壞座標報告
for y in $(seq 2011 2026); do                                                       # 2011 只做 2012 嘅期望表；每季淨係行一次
  "$PY" "$HERE/deep.py" "$SRC" "$W/agg" "$y" | tee -a "$W/agg.txt"
done
for y in $(seq 2013 2026); do "$PY" "$HERE/deepfeat.py" "$W/agg" "$OLD" "$W/table" "$y" | tee -a "$W/feat.txt"; done
for y in 2014 2020 2026; do                                                         # 每季抽季頭、季中、季尾
  days=$(cut -d, -f"$(head -1 "$OLD/feat.$y.csv" | tr , '\n' | grep -nx date | cut -d: -f1)" "$OLD/feat.$y.csv" | tail -n +2 | sort -u | awk '{a[NR]=$0} END{print a[int(NR*.1)+1], a[int(NR*.5)], a[int(NR*.95)]}')
  "$PY" "$HERE/deepfeat.py" "$W/agg" "$OLD" --check "$y" $days | tee -a "$W/check.txt"
done
"$PY" "$HERE/pack_d.py" "$W/table" "$W/up_a" shotq mate | tee "$W/pack.txt"          # 兩包各自有齊底；放唔落會停，唔截季
"$PY" "$HERE/pack_d.py" "$W/table" "$W/up_b" rot | tee -a "$W/pack.txt"
