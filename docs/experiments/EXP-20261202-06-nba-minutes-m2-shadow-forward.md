# EXP-20261202-06：M2 上場時間（P1）shadow forward —— 預先登記

- **日期**：2026-12-02（任何 forward 數據之前 commit）
- **狀態**：進行中（待接線）
- **來源**：EXP-20261202-05 P1 —— 上季 holdout 持續傷缺子集分鐘 MAE −0.29 [−0.41, −0.18]，但今季樣本細。
- **接線（唔改發佈）**：`nba_minutes.py` 加 `pool_persist`（上一場已缺陣而 21:00 production ESPN `Out` 嘅常規球員平時分鐘總和）同 P1 兩個交互項；係數凍結 = EXP-20261202-05 dev 擬合（`patches/nba_minutes_m2/result_m2.json` 同 fit 腳本重現）；每腿多一個 `p_s3`（同 `p_s2` 一樣計法，只換時間預測）寫 sidecar／ledger `model_obs`。`p_final` 唔變。
- **母體**：12-03 起每腿第一個開波前 production model_obs，有 `p_s2`、`p_s3`、價、結算。
- **主指標（兩個，都要過）**：
  1. 分鐘：持續傷缺 ≥ 20 嘅球員場次，P1 預測分鐘對 V2 嘅 MAE 差（按日 bootstrap 2,000，seed 20261206）CI 上限 < 0；全體 CI 上限 ≤ 0。
  2. 機率：MS2 用 `p_s3` 代 `p_s2`（凍結 MS2 係數）對 live MS2 嘅 log-loss 差 CI 上限 < 0（全腿）。
- **夠數**：持續傷缺子集 ≥ 400 球員場次**而且** ≥ 21 個比賽日；判一次、凍結；`nba_forward_tracker` 登記，夠數 Telegram primary。
- **過咗**：交 Kelvin 決定以 P1 取代 minutes_v2（新 probability_model_id、精選新 RULE、forward）。唔准提早判、改門檻。

## 修訂 1：Kelvin 決定「先上線、forward 監察」（2026-12-02，任何 forward 數據之前）
- Kelvin 12-02：「主力傷退同回歸肯定有 signal…有 signal 要上咗先，跟手 forward 再 monitor」。
- 屬 **user-accepted experimental live**（先例：HKJC EXP-20261008-03 winsor10）：唔改寫 EXP-20261202-05 判決（NEEDS MORE TESTING 照錄），亦唔聲稱過咗 gate。
- **live**：時間預測改用 P1（minutes_m2）→ `p_s3`；發佈 `p_final` = MS2 公式用 `p_s3`（凍結 MS2 係數不變）；新 `probability_model_id`；精選新 RULE 版本（F250／F1000 由新版本重新計）。
- **rollback shadow**：舊 MS2（用 `p_s2`）照計，寫 `p_ms2_v2`；`WC_NBA_MINUTES_MODEL=v2` 回退 —— **由下一份新生成嘅報告起生效**；已生成、符合快取條件嘅報告保留原版（模型 ID 照記，唔會混）。
- **解讀口徑（Sol 12-03）**：SC／MP 等 forward 由 M2 上線日起**按 `probability_model_id` 分段**（`nba_engine:ms2:` vs `nba_engine:ms2m2:`），唔可以混埋一齊判。持續傷缺刻意計入 Out／Doubtful／停賽／Inactive／IR（都係「21:00 已知唔落場」），只排除 `Not On Verified Roster`（離隊）。M2F 評估只收 `tip_unknown` 唔係 True 嘅腿（確認係賽前）。Dashboard「點解揀」只喺 M2 報告顯示 M2 分鐘／p_s3。
- **forward 監察（凍結）**：同上面主指標，但方向調轉做護欄：夠數（持續傷缺 ≥400 球員場次＋≥21 日）時，若舊 MS2（`p_s2`）對新 `p_final` 嘅 log-loss 差 CI 上限 < 0（舊版顯著較好）→ `recommend_rollback`（Kelvin 決定）；否則維持。分鐘 MAE 子集照報。

## 修訂 2（Opus 2026-12-02，實作前定）
- 跟 MS2 11-27 上線先例：**唔開新精選 RULE**、F250／F1000 唔重設；記錄以 `probability_model_id`（`nba_engine:ms2m2:` vs `nba_engine:ms2:`）分模型。
- 實測（Ware，12-03 情境）：Turner 入 `pool_persist`（25.0），v2 24.9 → M2 26.0 分鐘（近兩場實際 29–31）：方向啱但只追到部分。已知限制：比賽中受傷嘅第一場（上一場有打）唔算持續傷缺。
