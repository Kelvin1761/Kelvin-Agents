# HKJC J1 逐訊號消融（未完成）

現時只完成部分 dev 輸入；**不能執行研究或提交 Colab**。原 `scratch/hkjc-j1-ablate/dev/` 有 352 個日期分檔賽果、3,323 場 D1 歷史回放及 SHA-256 manifest。r3 輸出去 `dev-r3/`，另按匹載入原馬匹頁，立即丟棄 2024-08-01 起往績，再排序和輸出；沒有時間戳的 profile 和 snapshot 不輸出，2020 之前往績保留作特徵暖身。D1 是舊歷史 baseline，未核對能否重現凍結現行 baseline；不作現行模型或研究結論。結果檔的賽事日期已與檔名逐一核對。D1 按日期順序讀取，遇到截止日後只讀當筆日期前綴，沒有解碼其內容。

重建（請先移走舊 pack，腳本不覆蓋已有賽果檔；確認外置碟掛載）：

```sh
python3 docs/experiments/patches/hkjc_j1_ablate/pack.py
```

尚欠：建立事件資料和特徵 as-of 資料、填妥資料可得性、配備和贏馬分 live/replay 對照；建立只讀隔離 pack 的 loader、逐季重 fit／機率校準、配對統計和逐場交叉表。舊 `features.load()` 和 `diag_full.load_runs()` 讀全庫且會將部分缺資料當零，不能直接用。2019/20 回放不在本 pack，不能訓練第一個外折；現有 pack 未經全面欄位及時間洩漏核對。

Colab CLI log 同 `WongChoiControl/colab_jobs.jsonl` 不在本 sandbox 可寫範圍；待完成研究程式、隔離輸入及 `job.sh` 後，交 Opus 喺有權限環境執行 `colab_job.py run --holdout-after 2024-07-31 --gpu none`，並帶齊 repo bundle。現階段沒有 job.sh、沒有提交、沒有結果；不應將上述命令當作可執行完整工作。

驗證以合成資料測試日期隔離；現有 dev pack 日期另作獨立檢查。`./檢查.sh --quick` 的營運健康檢查會讀近期資料，依本次指示不作 holdout 評估或調參。沒有執行完整測試或研究。

配備 `gear_on`／`gear_off` 沿用 EXP-20261117-05 的馬匹頁歷史配備欄，當日資料沒有確認為賽前快照，屬原實驗同樣的已知限制；贏馬分亦需核對 replay／live。事件資料缺失須與確實沒有事件區分，不能直接當零。現時未產生特徵，因此尚未檢驗特徵 as-of 日期。

2026-12-16 核對：`build_joint.page_feats` 讀目標日馬匹頁的 `rating`、`class`、`distance` 和 `gear`，而 pack 只保存按賽事日期標記的往績，沒有這些欄位的賽前發佈時間或快照；不能憑日期斷言它們賽前已知。原 `diag_full.load_runs` 使用全庫索引，事件報告缺失時亦回傳 `None`，不能直接用來建立隔離 pack。待找到可核實賽前來源及 dev 隔離的事件資料後，才能產生 13 項、計算觸發率／缺值率及逐馬核對；目前沒有這些結果。
