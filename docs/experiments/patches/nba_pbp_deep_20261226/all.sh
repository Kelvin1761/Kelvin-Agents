#!/bin/bash
# all.sh <公開檔資料夾> <repo 根目錄> <新工作資料夾> [python] [舊 129 欄特徵表資料夾（可選，只做新舊行數對數）]
# 2011 起逐季核對場次同重砌（agg／shot／deep／pair 同一批 ok 場）→ 重建乾淨 102 欄底表 → 貼舊 23 欄 _pb_（129 欄）→
# 截止日核對 → 貼三組新特徵（148 欄）→ 截止日核對 → 打兩包上載檔（up_a／up_b）→ 印對數同容量報告。唔會練模型、唔會判、唔入隊。
# 任何一季常規賽剔場 >3% 或者容量超限會即停，唔截季唔減精度；剔咗邊場同原因睇 <工作夾>/agg/games.<季>.csv。
set -euo pipefail
SRC=$1 REPO=$2 W=$3 PY=${4:-python3} OLD_BASE=${5:-} HERE=$(cd "$(dirname "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
[ -d "$SRC" ] || { echo "搵唔到公開檔資料夾：$SRC" >&2; exit 1; }
[ -f "$REPO/.agents/skills/nba/nba_engine/model.py" ] || { echo "搵唔到 repo：$REPO" >&2; exit 1; }
[ ! -e "$W/up_a" ] && [ ! -e "$W/up_b" ] || { echo "$W 已有上載包，要用新工作資料夾" >&2; exit 1; }
mkdir -p "$W/tmp"
export TMPDIR="$W/tmp"

# 1. 由最新季倒數選季（2026 → 2011）；任何一季 >3% 即停
"$PY" "$HERE/deep.py" --select "$SRC" "$W/agg" | tee "$W/selection.txt"

# 2. 逐季重砌 agg、shot、deep、pair（2011 → 2026，8GB 記憶體逐季跑）
for y in $(seq 2011 2026); do
  "$PY" "$HERE/deep.py" "$SRC" "$W/agg" "$y" | tee -a "$W/deep.log"
done
"$PY" "$HERE/deep.py" --verify-all "$W/agg" 2011 2026 | tee -a "$W/deep.log"

# 3. 用同一份 games.<y>.csv（status == ok）逐季重建 102 欄底表（2013 → 2026）
for y in $(seq 2013 2026); do
  "$PY" "$HERE/build_base.py" "$SRC" "$REPO" "$W/agg" "$W/base102" "$y" | tee -a "$W/base102.log"
done

# 4. 只用已封存 agg.<y>.parquet 貼返舊 23 欄 _pb_（乾淨 129 欄底表）＋動態截止日核對
for y in $(seq 2013 2026); do
  "$PY" "$HERE/basefeat.py" "$W/agg" "$W/base102" "$W/base129" "$y" | tee -a "$W/base129.log"
done
for y in 2014 2020 2026; do
  DAYS=$("$PY" -c "import pandas as pd; d=sorted(pd.read_csv('$W/base102/feat.$y.csv', usecols=['date']).date.unique()); print(d[0], d[len(d)//2], d[-1])")
  "$PY" "$HERE/basefeat.py" "$W/agg" "$W/base102" --check "$y" $DAYS | tee -a "$W/check_base.log"
done

# 5. 貼三組新特徵（19 欄 → 148 欄）＋動態截止日核對
for y in $(seq 2013 2026); do
  "$PY" "$HERE/deepfeat.py" "$W/agg" "$W/base129" "$W/deep148" "$y" | tee -a "$W/deep148.log"
done
for y in 2014 2020 2026; do
  DAYS=$("$PY" -c "import pandas as pd; d=sorted(pd.read_csv('$W/base129/feat.$y.csv', usecols=['date']).date.unique()); print(d[0], d[len(d)//2], d[-1])")
  "$PY" "$HERE/deepfeat.py" "$W/agg" "$W/base129" --check "$y" $DAYS | tee -a "$W/check_deep.log"
done

# 6. 打兩包上載檔（唔截季唔減精度，超限即停）
"$PY" "$HERE/pack_d.py" "$W/deep148" "$W/up_a" "$W/agg" shotq mate | tee "$W/pack_a.log"
"$PY" "$HERE/pack_d.py" "$W/deep148" "$W/up_b" "$W/agg" rot | tee "$W/pack_b.log"

# 7. 印剔場率、底表新舊行差、兩包大細、守門檢查同 train_d/judge5 清單行
if [ -n "$OLD_BASE" ]; then
  "$PY" "$HERE/report_pbpdeep.py" --work "$W" --old-base "$OLD_BASE" | tee "$W/report.txt"
else
  "$PY" "$HERE/report_pbpdeep.py" --work "$W" | tee "$W/report.txt"
fi
