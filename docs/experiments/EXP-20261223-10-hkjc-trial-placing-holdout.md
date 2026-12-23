# EXP-20261223-10 HKJC 試閘名次＋時間 R2：holdout 單次確認 — 預先登記

2026-12-23，Kelvin K109／K111。候選 = `frozen_r2.json`（dev 四季擬合一次，之後唔准改）。家族：T1、T2、D1、N1、R、RT、R2、RQ 全部只喺 dev 睇過；holdout 只開 R2 一個。

- 前置：Astra 覆核 ACCEPT（或者 FIX 修完再 ACCEPT）；未過唔開。
- 資料：現行引擎重播 2024-09-01 至 2026-07-31（只喺本機，唔上 Colab），加封存試閘頁同期資料；時間標準繼續只用之前日子。試閘選取窗同 -08 一樣。
- 判決：`hkjc_replay_compare_v5.py --window holdout`，v5.2 全部護欄，開一次。附報市場差距、初出／非初出只描述。
- PASS → 出決定卡交 Kelvin，建議試上線＋forward 撤回監察。REJECT → 唔上，唔改細節重試。
- 記入 `holdout-ledger-hkjc-replay.md`。

## 修訂（2026-12-23，開 holdout 之前；Astra 五點＋基準過期）
1. **基準**：全部改用現行 main 18176399 嘅本機重播（dev 四季＋holdout 兩季同一引擎）。先用 `final.py dev` 重判 dev（逐季 walk-forward、v5.2），**dev 唔 PASS 就停，唔開 holdout**。PASS 先用四季重擬合一次係數寫入 `frozen_final.json`，取代 `frozen_r2.json`；特徵、規則、欄位一樣唔改。
2. **流程**：`final.py` 係唯一可執行版本，規則寫喺檔頭（同日先計後入、烙號次序、600 筆中位數、30 筆門檻、空評語、同日重複、缺時間）。唔同研究版之處只有同日入歷史次序由讀檔次序改做固定次序；dev 逐匹差要附報。
3. **校準同完整性**：比較器輸入係 dev＋holdout 合併檔；候選 dev 部分用凍結係數，(a, α) 只由 dev fit。開之前核對：baseline 同候選場次、馬號、名次完全一樣，每場都有排位表，冇重複；預期 holdout 賽日同場數由 replay_all 資料夾數得出，缺場就停。輸入檔 sha256 開之前寫入本檔。
4. **家族同歷史接觸**：EXP-20261124-17「初出馬試閘時間」曾喺 2024/25–2025/26 睇過（−0.00051 PASS，只做 shadow）。R2 名次部分未喺 holdout 睇過，但時間×初出部分唔可以話未接觸。所以當同一家族第二個候選：主指標用 Bonferroni，Δlog-loss **97.5% CI** 上界 < 0 先算過，其餘 v5.2 護欄照舊。
5. **首選傷害附報**（唔改判決門檻，但同決定卡一齊交 Kelvin）：原首選係最低 SP／唯一最低 SP、冇初出馬、第五班、沙田草／跑馬地／泥地；各報首選贏差、頭二入位差同 95% 賽日 CI。
6. 修訂要 Astra ACCEPT 先開。
