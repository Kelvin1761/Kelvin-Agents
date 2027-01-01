# EXP-20270101-02 重建同封存

由 repo 根目錄執行。下列所有建表、功效、打包、smoke 指令只需本機檔案。每次重建用新目的地。掛載檢查要喺建立暫存夾之前做。

```sh
set -eu
disk='/Volumes/Kelvin Hardisk 1'
mount | rg -F " on $disk (" >/dev/null
archive="$disk/WongChoi-Archive"
work="$archive/scratch/nba-tipmoney-20270101"
mkdir -p "$work"
export TMPDIR="$work" PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
p=docs/experiments/patches/nba_tipmoney_20270101
py="$archive/scratch/nba-model-20261224/venv/bin/python"
src="$archive/research/nba-hoopr-20261224"
pdf="$archive/research/nba-official-injury-20270101"
base="$archive/scratch/nba-model-20261224/season27/feat.2027.csv"
previous="$archive/scratch/nba-tip-20270101/formal-pack"
v2="$HOME/wt/logs/nbaabs/v2"
live="$HOME/wt/logs/nbaabs/profit3/pred27_L.npz"
snaps="$HOME/WongChoiData/Wong Choi NBA Analysis"
ledger="$HOME/WongChoiData/NBA_Market_Eval/ledger"
build=$(mktemp -d "$work/rebuild.XXXXXX")
python3 -B "$p/offparse.py" "$pdf/season27/pdf" "$build/pm.jsonl"
"$py" -IB "$p/build.py" calibrate "$src" "$pdf/parsed.jsonl" "$build/q.json"
"$py" -IB "$p/build.py" build "$src" "$base" "$build/pm.jsonl" "$v2/list_2100_2027.csv" \
  "$build/q.json" "$snaps" "$v2/s27real/table/feat.2027.csv" "$build/panel"
python3 -B "$p/power.py" "$build/panel" "$ledger" "$live" "$build/seal"
python3 -B "$p/pack.py" "$previous" "$build/seal" "$build/smoke-pack" --smoke
NBA_ROOT="$build/smoke-pack/inputs" NBA_OUT="$build/smoke-results" \
  "$py" -IB "$build/smoke-pack/run_colab.py"
python3 -Bm pytest -q -s -p no:cacheprovider "$p/test_tipmoney.py"
python3 -B "$p/pack.py" "$previous" "$build/seal" "$build/formal-pack"
```

`calibrate` 只食五個歷史季。`build` 會核下午官方報告、歷史 Questionable 計數、新底、早段名單同 L 特徵。`panel.csv` 供預測，`index.csv`、`box.csv`、`receipt.json` 留本機。`power.py` 會核正式 L 分佈指紋，再由 dev ledger 鎖價。功效、逐日分母、剔除同原檔指紋喺 `seal/design.json`，逐線鎖價喺本機 `seal/lines.json`。功效全部低過 50% 時正式打包會停。兩次建表可以比對 receipt 入面嘅資料檔 SHA，同一路徑嘅 panel 重鎖可以逐 byte 比較兩份 seal。

## 總指揮覆核後先用

今輪交付嘅正式包喺外置碟 `scratch/nba-tipmoney-20270101/frozen-pack`。凍結判官係打包後嗰份 `judge.py`，當中已封入共用函數。只用現有 NBA guard 核准嘅 `job.json` 所列 runner 同 18 個 CSV gzip。T4 上限一小時，連隊列緩衝預留 1.75 CU；實際用量未測。

以下係日後登記、入隊指令，本次交付冇執行。判官收到成功 attempt 嘅 `{result}`。登記時封存判官、manifest 指紋同參數。判官再由 manifest 核本機 design、線表、box、ledger 日期集合、逐檔 SHA、預測行次序同 PMF。

```sh
set -eu
pack='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-tipmoney-20270101/frozen-pack'
id=nba-tipmoney-20270101
sha='087e8969a6e1b1fc7d7f0352fabdaf3f00fffad297f0c5ae69fdd1089991841b'
(cd "$pack" && shasum -a 256 -c - <<'SUMS'
087e8969a6e1b1fc7d7f0352fabdaf3f00fffad297f0c5ae69fdd1089991841b  manifest.json
9bb9292f170db738f2ab88caea2a41c6fba9bdd8c7cff3aa67615a79a86d84a9  judge.py
31effa012ec068e952104bdbc6e2208e2311d0532906be8ad484d2e359ddeec3  run_colab.py
1ca3822c10986ce05a9e9b56d7cebd65940ae9d49fa4279e915d0147f0d44403  job.json
SUMS
)
python3 .agents/scripts/colab_followup.py register --id "$id" --judge "$pack/judge.py" \
  --dep "$pack/manifest.json" --arg '{result}' --arg "$pack/manifest.json" --arg "$sha" \
  --title 'EXP-20270101-02 NBA 下午名單對真盤口'
python3 .agents/scripts/colab_queue.py add --id "$id" --job-json "$pack/job.json" \
  --title 'EXP-20270101-02 NBA 下午名單對真盤口' --est-cu 1
```

本機判官只需 Python 同 NumPy。原始指標、分組 ROI、舊價比較寫入 followup 嘅 `output.txt`。價、線、L 真盤比較、賽果、功效清單同本機判官都留喺本機。外置碟需要繼續掛載，舊包同 seal 路徑要保留。輸入有變會停判。
