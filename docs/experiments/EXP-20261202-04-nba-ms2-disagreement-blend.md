# EXP-20261202-04：MS2 加「分歧保險掣」（M1）—— walk-forward（預先登記）

- **日期**：2026-12-02（計算之前 commit）
- **狀態**：**REJECT**（D1 冇好過 live C0；分歧項本身只有邊際貢獻）
- **決定人**：Kelvin 12-02「我哋模型呢個 blindspot 太大，要修；唔應該手動 skip」（Kel'el Ware REB 細 9.5：S2 35.1% 對市場 55.9%，差 20.8pp；Turner 傷出後上場時間被低估）。
- **證據來源**：EXP-20261202-02 H2 —— |p_s2 − 1/價| ≥ 0.15 嘅腿，MS2 平均偏向 S2 約 7pp（1,536 腿，Holm p 0.0015）。
- **候選（凍結）**：`logit p = a_stat + β·logit(1/價) + γ·logit(S2) + γ_hi·logit(S2)·1[|S2 − 1/價| ≥ 0.15]`（四個 stat 截距、clip 0.02–0.98，無 ridge）= **D1**。
- **對照**：C0 = 現行凍結 MS2（live）；C1 = 同一形式但冇 γ_hi（純擴窗重擬合，分開「重擬合」同「分歧項」嘅貢獻）。
- **方法**：沿用 EXP-20261201-23 walk-forward 同配對（`nba_ms2_walkforward/evaluate.py`）；擬合由 11-03 起，每個評估日只用之前嘅腿；**評估日 2026-11-27 起至 ledger 最新已結算日**（同 -23 同一新窗，屬重複使用 → 下面要求 forward 確認）。
- **主指標**：對 C0（live）嘅平均 log-loss 差；按日 cluster bootstrap 2,000 次（seed 20261202）；D1、C1 兩臂 Holm（單邊改善）。另報 flagged 腿子集 log-loss 差同 D1 − C1。
- **KEEP（候選上線）** = D1 Holm 後 CI 上限 < 0 **而且** D1 − C1 點估計 < 0（分歧項本身有貢獻）。過咗都要：(1) 精選重播報換注數同 ROI；(2) 由 Kelvin 決定上線，上線＝新 `probability_model_id`＋精選新 RULE，並以 forward 確認。
- 唔准事後改 0.15 門檻、加候選、改窗。
- 腳本：`docs/experiments/patches/nba_ms2_disagree/run.py`。

## 結果（Opus 2026-12-02；`patches/nba_ms2_disagree/result_20261202.json`）
評估 11-28…12-02，6,307 腿（flagged 337）；冇擬合失敗。
| 對 C0（live，正 = 差咗） | Δlog-loss | 95% CI | Holm |
|---|---:|---|---:|
| D1 分歧保險掣 | +0.00095 | [−0.00016, +0.00207] | 1.0 |
| C1 純重擬合 | +0.00132 | [+0.00008, +0.00253] | 1.0 |
| flagged 子集 D1 | +0.00430 | [−0.00564, +0.01349] | 1.0 |
| D1 − C1 | −0.00037 | [−0.00069, +0.00002] | 0.052 |
- **判決 REJECT**：D1 唔好過 live；重擬合本身令表現變差（同 EXP-20261201-23 一致），分歧項只係邊際抵銷。
- 解讀：H2 嘅偏差真，但根源係 S2（上場時間估錯），唔係混合比例；調 γ 修唔到。下一步 **M2：上場時間模型識認角色轉變**（Astra 設計 → Terra 重擬合 → gate）。精選 DS／AV 紙上 arm 照跑。
