# AU Stage 2 ①：來源審計結果（未能評估）

預先規格見 [README](README.md)。審計僅讀取白名單、指定兩張 dev 表，以及資料根 `AU_Mobile_Sectionals` 的目錄及檔名；沒有讀 BASE JSON、holdout 或非白名單日期的手機頁內容。

白名單 3,015 場、83 個賽日，日期 2026-08-05 至 2026-10-27；指定 dev 表找到 3,009 場／29,001 匹，raw 以場次／馬號配對 29,001 匹。手機存檔目錄由 2026-11-17 至 2026-12-06，**白名單 83 日沒有一日有手機 JSON.gz 頁面**。此是已檢查的資料根下的頁面覆蓋率，並非斷言其他地方絕不存在存檔，也不等同已對每匹計算可用性。

指定 raw 表沒有往績日期、上仗 RaceL600、800 米位置或上仗馬數，因此無法獨立計算既有 Lpos；手機頁本身亦沒有 RaceL600 或 800 米位置。現有 Lpos 的 a、b 由 2026-11-06 前資料擬合，晚於本 dev 期，不能作歷史常數。沒有足夠資料識別每匹真正上仗及構造特徵，觸發組、係數、前推、配對 log-loss 和 CI 均**未計算**；不可將缺失補零後的零差距當成實驗結果。亦未能驗證賽前版本和追加未來資料不變性。

待總指揮決定：能否提供白名單日期、可核實來源時點的手機逐駒頁和上仗 formguide 欄位，並明確授權新增資料來源；或者預登記一個使用後續新資料的獨立 forward 設計。單靠放寬取頁日期或借用 11 月係數會引入時間與身份風險，不能修復現有實驗。

重現審計：

```sh
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 docs/experiments/patches/racing_full/stage2/au_sectional_audit.py
```

機器可讀計數及欄位見 [au_sectional_audit.json](au_sectional_audit.json)。
