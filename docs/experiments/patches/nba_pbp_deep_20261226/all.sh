#!/bin/bash
# all.sh <公開檔資料夾> <現有 131 欄表資料夾（feat.<季>.csv、label.<季>.csv）> <工作資料夾> [python]
# 逐季彙總（已有就跳過）→ 貼三組特徵 → 截止日核對。唔會練模型、唔會判。
set -euo pipefail
SRC=$1 OLD=$2 W=$3 PY=${4:-python3} HERE=$(cd "$(dirname "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
"$PY" "$HERE/deep.py" --quality "$SRC" $(seq 2011 2026) | tee "$W/quality.txt"      # 逐季壞座標報告
for y in $(seq 2012 2026); do                                                       # 2013 季要用 2012 做上一季，2012 嘅期望表要 2011
  [ -s "$W/agg/pair.$y.parquet" ] || "$PY" "$HERE/deep.py" "$SRC" "$W/agg" "$y"
done
for y in $(seq 2013 2026); do "$PY" "$HERE/deepfeat.py" "$W/agg" "$OLD" "$W/table" "$y"; done
for y in 2014 2020 2026; do                                                         # 每季抽季頭、季中、季尾
  days=$(cut -d, -f"$(head -1 "$OLD/feat.$y.csv" | tr , '\n' | grep -nx date | cut -d: -f1)" "$OLD/feat.$y.csv" | tail -n +2 | sort -u | awk '{a[NR]=$0} END{print a[int(NR*.1)+1], a[int(NR*.5)], a[int(NR*.95)]}')
  "$PY" "$HERE/deepfeat.py" "$W/agg" "$OLD" --check "$y" $days
done
