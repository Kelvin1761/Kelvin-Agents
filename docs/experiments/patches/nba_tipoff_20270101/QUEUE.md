# EXP-20270101-01 判官登記同入隊

甲1 已拍板，口徑見[預先登記稿](../../EXP-20270101-01-nba-tipoff-model.md)。A／AS 由賽後 box 還原，缺身份列或明列非教練 DNP 計缺陣；DNP 原因空白當未知。active 少過九人，該隊當未知。近三季抽查嘅缺名主力約一成未對到官方下午 5 時名單。

喺 repo 根目錄、獨立覆核及設計功效過關、正式包已經封存之後，由總指揮執行。T4 外推 0.84 CU，預算 1 CU，含 timeout 緩衝預留 2.5 CU。先登記判官，成功先入隊。判官同 manifest 必須指住同一個正式包。

```sh
set -eu
p=docs/experiments/patches/nba_tipoff_20270101
id=nba-tipoff-20270101
pack='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-tip-20270101/formal-pack'
python3 .agents/scripts/colab_followup.py register --id "$id" --judge "$p/judge.py" \
  --dep 'repo:docs/experiments/patches/nba_absence_share_20261231/judge_sealed_ref.py' \
  --dep "$pack/manifest.json" --arg '{result}' --arg "$pack/manifest.json" \
  --title 'EXP-20270101-01 NBA 臨開場模型'
python3 .agents/scripts/colab_queue.py add --id "$id" --job-json "$pack/job.json" \
  --title 'EXP-20270101-01 NBA 臨開場模型' --est-cu 1
```

