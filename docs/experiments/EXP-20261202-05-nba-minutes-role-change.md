# EXP-20261202-05：NBA 上場時間模型識認「持續角色轉變」（M2）—— 預先登記

- **日期**：2026-12-02（計算之前 commit）
- **狀態**：**NEEDS MORE TESTING**（holdout 強烈支持，但預先登記「4 fold 全負＋今季唔變差」未過）→ shadow forward
- **決定人**：Kelvin 12-02「blindspot 太大，要修」「M2」。Astra 未有額度，Opus 設計。
- **起因**：Kel'el Ware（MIL）Turner 11-28 長期傷出後連續正選 31、29 分鐘，minutes_v2 估約 24 → S2 REB 10+ 35.1% 對市場 55.9%。EXP-20261202-04（M1 調混合比例）REJECT → 根源喺上場時間。
- **基礎**：EXP-20261111-03 minutes_v2 語料同擬合（`patches/nba_minutes_v2`）；當時「當日傷缺」上限 −0.175 MAE，但因用當場 DNP 標為上限。
- **新特徵（凍結）**：
  - `pool_persist` = 上一場球隊比賽冇上場、**今場亦冇上場（非教練決定）** 嘅常規球員（近 10 場平均 ≥ 15 分鐘）平時分鐘總和。訓練用當場 DNP；live 用 21:00 production ESPN `Out`（只計上一場已缺陣嘅球員 → 持續傷缺，21:00 已知）。
  - `persist_start` = `pool_persist` × 1[上一場正選]
  - `persist_last` = 1[`pool_persist` > 0] × (m_last − m_hl)
- **臂（凍結）**：V2 = 現行 minutes_v2 候選特徵組（shrink＋rest＋spread＋role＋pool_prev）；**P1 = V2 + 三個新特徵**；P0 = V2 + `pool_persist` 只一個（ablation）。
- **語料／切法**：同 EXP-20261111-03：2025-26 例行賽 dev（至 2026-02-08）／holdout（之後）＋今季至最新；母體 m_hl ≥ 15、有讓分。
- **主指標**：分鐘 MAE 對 V2 嘅差（配對、按日 bootstrap 1,000 次，seed 5，同原實驗）：dev 4 個時間 fold、holdout、今季。另報子集 `pool_persist ≥ 20`。
- **判決**：P1 候選 = dev 4 fold 全負 **而且** holdout 同今季 Δ CI 上限 ≤ 0 **而且** 子集（holdout 或今季）CI 上限 < 0。過咗之後：接入 S2 shadow（新 `p_s2` 版本）→ ledger walk-forward MS2 log-loss（同 EXP-20261202-04 方法）→ 精選重播 → Kelvin 決定上線（新 probability_model_id、精選新 RULE、forward）。
- 唔准事後改門檻（15 分鐘、20）、加特徵或改切法。
- 腳本：`docs/experiments/patches/nba_minutes_m2/`（由 v2 複本延伸）。

## 結果（Opus 2026-12-02；`patches/nba_minutes_m2/result_m2.json`）
語料 28,347 行（2025-26 23,775、2026-27 至 12-02 4,572）；母體後 dev 8,850／holdout 7,311／今季 3,683；`pool_persist`>0：892／1,128／172 行。

| P1 對 V2（分鐘 MAE 差，負 = 好） | Δ | 95% CI |
|---|---:|---|
| dev 4 fold | −0.011、+0.0013、−0.006、−0.006 | 3/4 負 |
| holdout 整體 | −0.030 | [−0.049, −0.014] |
| **holdout 持續傷缺 ≥20（986）** | **−0.290** | **[−0.412, −0.178]** |
| 今季整體 | +0.006 | [−0.005, +0.015] |
| 今季持續傷缺 ≥20（137） | +0.023 | [−0.179, +0.248] |
P0（只加 `pool_persist`）：folds −0.007、+0.017、−0.002、−0.013；holdout −0.023 [−0.036, −0.011]；holdout 子集 −0.208 [−0.308, −0.120]。P1 新係數：pool_persist +0.048／×上場正選 −0.024／持續時 (m_last − m_hl) +0.153。

- **判決 NEEDS MORE TESTING**：上季 holdout 喺目標子集改善約 5%（正係 Ware 類 blind spot），但一個 dev fold +0.0013、今季樣本細而跨零，未過預先登記。唔改標準。
- **下一步（另行預先登記 EXP-20261202-06）**：P1 接入 S2 shadow（`p_s3`，唔入發佈）→ 今季新比賽 forward。
