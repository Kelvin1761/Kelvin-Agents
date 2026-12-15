# 自學 v2 P2 真資料試跑：未完成

凍結來源：`~/WongChoiData/WongChoiControl/learning/splits/`。HKJC replay pack 寫喺外置碟 `scratch/learning-v2-p2-dryrun/hkjc.dev.json`：352/352 日期、3,323 場，SHA-256 `b4d4b0b81e49ad60cbf07141f3db392c1af258c1f93a6c4819922b3fc8f58c62`；日期齊不代表場次完整或賽前資料來源已核實。模型、結果和功能只是歷史重播，唔係上線依據。

AU 封存 split 106 日（至 2026-11-19），現有 replay pack 110 日（至 11-23），兩者唔同；builder 因而拒絕讀 replay，未產出 AU pack。需要總指揮確認哪個凍結 manifest 才是此任務有效來源，或提供精確匹配且已證明日期隔離嘅 replay。

兩個真隊列逐條報告同 SHA 喺外置碟 `scratch/learning-v2-p2-dryrun/queue-report.json`。LLM 隊列 AU 25、HKJC 64；關鍵詞隊列 AU 9、HKJC 23；全部缺少結構化 field，無法通過 specificity，全部 `unmapped_field`、保留待審。沒有六條合格假設，因此沒有真實假設判決、p 值或 LORD state；NBA／網球只做 pending_pack 預覽，原隊列未改。不能自行補入條件、方向、候選模型或功效假裝已預登記。

**盲態事故**：排查時先讀入整份 AU replay 作格式檢查，包含 11 月 20–23 日，之後才發現舊 split 截至 11 月 19 日。首次 quick 誤指向同一較寬日期 pack，進入 AU 數據合約時已中斷，不能排除亦有讀取該段。沒有用該段作擬合或假設評估；盲態影響須由總指揮判斷。

## Colab 命令（未執行；目前未具備輸入）

只有待獨立審查、預登記、檢查 PIT 與完整性，並產出 dev-only paired losses `pairs.json` 後，才可由 Opus 檢查並運行以下命令；這個只是既有 paired bootstrap 的運算，不會從 pack 構建候選或寫 LORD，不代表正式判決。`pairs.json` 每列需有唯一 `id`、`date`、`baseline_loss`、`candidate_loss`；截至日期按所用凍結 split 核實。以下示 HKJC：

```bash
S='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/learning-v2-p2-dryrun'
python3 .agents/scripts/colab_job.py run \
  --script .agents/skills/shared_wong_choi/colab_paired_job.py \
  --repo-bundle .agents/skills/shared_wong_choi/colab_job.py \
  --input "$S/pairs.json" --holdout-after 2024-07-31 --gpu none --timeout 3600 \
  --output "/content/paired-results.json:$S/paired-results.json" \
  --title 'HKJC preregistered dev paired calculation'
```

該命令和雲端上傳尚未測試；不得使用 holdout、未審核 pack 或臆造 paired losses。
