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

## 正式 dev 初篩（2026-12-15）

四個 domain 共用一條全局 LORD++ 帳，報表可分 domain；不得分帳或按季重開。新帳使用 `piecewise_v1`：γ₁–₅＝0.17、γ₆–₁₉＝0.01、γₜ＝0.01/[(t−19)(t−18)]（t≥20），α＝0.05、W₀＝0.025。設定摘要封存於帳內；舊帳缺省 `harmonic_pair_v0`，繼續沿舊序列，未知版本拒讀。

起帳前凍結方法、資料版本及排序；由第一個正式合資格、結果未曾被看過的測試起 t＝1。P2／P2.5 試判全部 exploratory，不進正式帳；已看過結果的假設不能重新包裝成新證據。

`racing_dev_score_v1` 使用賽前子組與 walk-forward 預測機率計資訊量，按當前 α 估算 power，最低樣本及 power ≥0.5 才進行按賽日 sign-flip 的單側 score 測試；bootstrap 為 512 一批，最多 2,000,000 次。計算預算不足記 `compute_budget`，power 或樣本不足記 `underpowered`；跳過時不計或回傳觀察 p、不推進時間及財富。

`racing_dev_score_v2`（2026-12-26）：子組、score、按賽日 sign-flip 零假設、LORD++ 帳、γ、α、最低樣本及 power ≥0.5 門檻全部同 v1 一樣，只改 p 值計法。`max(9999, ceil(10/α)) ≤ 2,000,000` 時照 v1 跑 MC（同一 seed，結果同 v1 完全一樣）；超出時改用 Rademacher 次高斯（Hoeffding）尾界 p＝exp(−(1−10⁻⁹)·T²/2)，T＝Σs_d/√Σs_d²，T≤0 或全零記 1，不再記 `compute_budget`。揀邊條路只睇當前 α 同固定上限（判決前已知）；在 |s_d| 已知下逐日正負號獨立對稱的零假設下，尾界 p super-uniform，而且一定不低於精確 sign-flip p，固定 seed 的 MC 在條件於該 seed 時已發現反保守反例，不能聲稱有效；v2 不應作正式判決，須先獨立設計及覆核新 rule。尾界路功效臨界值用 √(2 ln(1/α))，一定大過 z₁₋α，即只會比 v1 更嚴；50% 功效所需資訊量約 (10·√(2 ln 1/α))²，只隨 ln(1/α) 慢慢升，沒有硬牆，但全部係 null 時功效仍然會慢慢跌，這是真實限制。尾界路功效係高估的近似：只用總資訊量，未反映每日 score 同時構成統計量分母，合成模擬實際支持率明顯低過預估（例如預估 51% 實得約 27%，日數少時可以近 0），只作研究排序參考，算法未改。**正式新預登記仍用 v1（第 26 次測試起 `compute_budget` 運算限制仍然存在）；v2 只供研究**，草稿指定 v2 會記 `unmapped`，已封印的 v2 正式判決會跳過並喺報告列明；同一草稿 ID 一經分流就不會重新分類，改 rule 須用新 ID。已封印的 v1 預登記照用 v1 判，不遷移、不改寫；同語義假設不能換版本再登記。限制不變：score 偏斜（細子組、`model_over`）時對稱條件只屬近似；共用 dev 下多假設 p 值相依，5% 仍然只係近似。

順序固定為 au→hkjc→nba→tennis 輪轉，domain 內按 priority 降序及 ID 升序。掃完整隊列，首個合資格者才判；全部不合資格記 `blocked_no_eligible`，等新資料或其他 domain 候選，不可重開帳。共用資料、模型擬合、相依 p 值及篩選規則未證明 LORD++ 所需條件，因此 5% 只是近似 dev 初篩，並非嚴格 FDR 保證；其後仍須獨立 holdout 單次確認及 forward，入模由 Kelvin 決定。
