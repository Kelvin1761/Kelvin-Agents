# EXP-20261202-03：NBA 大細盤精選 —— 剔走「模型市場分歧 ≥15pp」紙上 shadow（預先登記）

- **日期**：2026-12-02（喺任何 forward 數據判決之前 commit）
- **狀態**：進行中（forward）
- **來源**：EXP-20261202-02 H2 支持（1,536 腿，分歧大時 MS2 過度自信約 7pp，Holm p 0.0015）。Kelvin 12-02「開」。
- **arm**：現行精選規則（`nba_engine/featured.py` RULE、日上限、作廢規則全部照舊）；如果該注借用嘅 milestone 腿（ceil(ou_line)+，第一個開波前 production model_obs）|p_s2 − p_market| ≥ 0.15（p_market = 1／milestone 價），**剔走、唔替補**。純紙上，唔發、唔上 ROI 板、唔改 live 精選。
- **重建**：全部由 market ledger 開波前紀錄重建（同 EXP-20261120-60 v2 shadow 一樣做法）；起點 2026-12-03（之後新出嘅精選）。
- **主指標**：「被剔走嘅注」$1 平注 ROI（21:00 價、ledger 結算、void 唔計）。
- **檢查點**：被剔走注 60 注中期（只報）；**150 注終判一次**、結果凍結；`nba_forward_tracker` 自動評估＋Telegram primary。
- **判決**：按日 bootstrap 2,000 次（seed 20261203）被剔走注 ROI 95% CI —— 上限 < 0 = **建議上線**（剔走嘅真係蝕；Kelvin 決定）；下限 > 0 = REJECT（剔走咗會賺嘅注）；跨零 = 未有證據，照記。
- **次要（只報）**：保留注 ROI、全部注 ROI、逐 stat。唔准改 0.15 門檻、改窗、改起點救。
- 判決腳本：`docs/experiments/patches/nba_featured_disagree/evaluate.py`（Terra 實作，Opus 收貨）。
