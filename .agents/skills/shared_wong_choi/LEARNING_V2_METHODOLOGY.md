# 自學 v2 草稿：市場欄位方法

AU 及 HKJC 今仗盤口、賠率不可作草稿輸入；HKJC 上仗賠率另按既有方法處理。NBA 及網球在落注時已知的盤線或賠率可作草稿條件，必須標記 `market_input=true`，並核實每筆歷史快照在落注時已可取得，不能用收市或賽後資料代替。

涉及市場輸入的 NBA 假設須用 NBA MS 市場尺比較；網球假設須用網球市場尺比較。具體市場基準、比較方法及功效須在獨立審核及預登記時確定；草稿並非已通過測試或批准入模，CLV 只作診斷。

## 限制

LORD++ 在共用歷史資料而 p 值相依時只屬近似 FDR 控制，不能保證整體假陽性比例為 5%。接受這個限制，因為 `dev_supported` 唯一後果是排隊做正式 A/B；正式 A/B 有自己的 holdout 及 Holm 校正，不代表批准入模。歷史 dev 初篩不能取代獨立驗證。

## AU 回放日期範圍

AU log-loss 尺係全語料逐週 walk-forward，冇獨立 holdout 日期。dev_inventory 嘅 AU 截止改為對齊回放資料（到 2026-11-23），唔再要求同 sealed split 一模一樣。回放 pack 的日期索引不證明場次完整或賽前資料來源。

## Opus 2026-12-15 預登記：賽馬 dev 候選及判決

六條草稿來自 `scratch/learning-v2-p1/hypothesis_queue.jsonl`，按既有 priority／ID 次序。每場以有數值馬匹的賽前欄位中位數為 comparator，子組為 condition 成立且 field 嚴格大於中位數。HKJC 檔位段沿用引擎定義，不能以馬號或檔位分代替檔位。

baseline 為 softmax(b·z)，HKJC raw、AU ability 各場標準化；b 以 market_ruler 的純模型 `_win_nll` 擬合，logp 設零，只用之前賽日，WARMUP_DAYS 和 REFIT_EVERY 沿用該模組。warm-up 不計。候選子組機率乘 1.10（model_under）或 0.90（model_over），全場歸一；只計子組有馬的場次。Δ 為候選減 baseline 的頭馬負 log 機率。

功效：假設候選機率為真，抽 200 次模擬頭馬，每次按賽日 block bootstrap 計 95% CI，上界小於零的比例為 power_at_dev；低於 0.5 記 underpowered，不推進 LORD、不扣 alpha。觀察資料的單側 p 為賽日 block bootstrap Δ≥0 的比例，依序輸入 LORD++。Opus 接受這是近似：共用資料及 bootstrap p 不保證 LORD++ 在相依下達到 5% FDR；dev_supported 只觸發正式 A/B，不代表批准入模。資料不完整或賽前來源未核實要清楚列明，不能憑空補值。


## 最低樣本

子組 distinct 賽日少於 20 日或子組馬次少於 100，判 `underpowered`（原因 `min_sample`）；不模擬功效、不扣 alpha、不推進 LORD 時間。兩項均達門檻才進行功效模擬。
