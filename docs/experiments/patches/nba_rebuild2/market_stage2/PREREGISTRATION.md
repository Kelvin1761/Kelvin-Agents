# NBA PTS 市場對照：預登記（2026-12-08）

研究用途，先於讀取 T4 dev 腿內容及計算結果寫下；不讀 2026-11-29 之後資料，亦不觸碰 holdout。母體為指定 t4-nba-dev 的 2026-10-23 至 2026-11-28 已結算 PTS over/under 腿。資料重複、推盤、無效盤或概率等問題須明確記錄，不以結果篩選。比賽日按源資料日期；每腿等權，同一日為 bootstrap 群組。

B 使用 stage0b/stage1 的 PTS B 結構與負二項分佈，倍率及 dispersion 從 2025-26 球季合資格球員場次擬合；各腿特徵只用嚴格早於比賽日的 box，優先 2026-27 已完成比賽，沒有就使用 2025-26 歷史。沿用原模型最近 10 場、收縮及背景處理；如來源或特徵不能按原定義重建，不假造預測。以原盤 line 計 over 尾概率，並把 under 腿的 p_final、結果及市場方向轉為 over；整數線 push 不作二元 log-loss。缺歷史、身份、對手、結果或無效概率逐類報覆蓋，不以零填充。

臂：B、原快照 p_final、同一盤 over/under Sportsbet 價的比例去水概率、B 與去水市場 logit 各 50% 平均。不得用單邊價推算去水。所有臂用 1e-10 至 1−1e-10 截斷計 log-loss。主要配對差 B−p_final（全體可配對腿及 two-way 子集）及 B−市場（two-way 子集）；負數表示 B log-loss 較低。另報各臂平均 log-loss、十個固定 0.1 概率桶的平均預測與實際 over 率、樣本及覆蓋。每個比較在共同有效樣本計算；每個賽日整群重抽 10,000 次，固定 seed 8，95% percentile CI；不因樣本或結果更改規則。報告依賴、缺失、時間截點和探索性限制；不聲稱收益或可部署性。

## 盤口格式更正（計算指標前）
檢查 T4 builder 及 `nba_market_ledger.py` 後，確定 T4 只輸出整數 milestone X+，label 是 actual ≥ X，且配對 two-way 是 over X−0.5；因此沒有整數線 push。前文將整數線視作 O/U 的假設不適用本資料，B 應計 P(PTS ≥ X) = NB survival(X−1)，所有 T4 已驗證 hit/miss 依原 label 使用。這是根據資料格式作出的預先修正，不是根據結果揀規則。T4 日期為悉尼 target date，ESPN scoreboard 日期為美國賽日；須保守確保賽前可得，不可僅比較兩種日期字串。
