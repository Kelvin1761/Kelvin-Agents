# EXP-20261209-03 — Tennis 模型向市場收縮：dev 協議

- 2026-12-09；B 級研究，無生產變更；KEEP／holdout 由總指揮處理。先前 30 日殘差係探索動機，唔係確認證據。
- 舊研究：EXP-20261116-08 B 模型 Platt REJECT、C 市場錨定 REJECT；EXP-20261125-07 校準板、-10 分歧 shadow；EXP-20261110-03 模型對市場冇證據增量；EXP-20261009-01 任意 shrink／Platt 舊否決；EXP-20261027-05 首價 PIT 與可交易性。搜尋 logit 與 market：-08 C 同 -10-03 試過帶截距、可擬合係數嘅市場錨定回歸；未見今次固定係數和為一嘅網格實驗。
- 功效預檢：先執行 `PYTHONDONTWRITEBYTECODE=1 python3 .agents/skills/shared_racing/scripts/power_precheck.py --help`；此工具僅支援 AU／HKJC 賽馬，無網球或二元機率模式，無有效網球 power 結果。不得假稱通過。正式判決須按 tennis-v1 逐 family 至少 600 場及 power。

## 預定方法（未量度前）
- 沿用 -08 道具研究 dev：賽日 ≤ 2026-10-15；2026-10-16 起不得讀取或用來調參。該分界係舊實驗 holdout，不代表它仍是未碰過的獨立 holdout；總指揮須另鎖全新 untouched 時段。
- 固定 w = 0.0, 0.1, …, 1.0；p' = sigmoid(w logit(p_model) + (1-w) logit(p_market))，數值邊界夾至 [0.0001, 0.9999]。w=0 完全抄市場，消除模型 edge；w=1 原模型。
- 市場只用可驗證賽前最早快照 MIN(id) 同一盤兩邊，現行 proportional 去水；預測、價格、盤口、方向及時間須忠實配對。價若先於預測，必須標示其當時可交易性未知；不可用另一盤或無法驗證嘅存檔頂替。PIT、非 disputed、已結算 WON/LOST、六個精選 family；同一批樣本配對。只讀 dev，無法識別快照／預測時點就停。
- 按賽日分連續五個時間 fold；前一 fold 作初始訓練，其後每 fold 用之前所有 folds 的 pooled LL 最低 w（同分選最接近 1 者）；分別報每個固定 w 四個後續 fold 評估，及 walk-forward 動態 w。最終建議權重只用 dev 所有 fold LL 最低者，屬探索性。Brier 並列主指標，P/L 次要；結果不作選 holdout 或宣布 KEEP。
- 每 w 報 LL、Brier、同市場差（各指標差及平均絕對概率差）、以現行精選規則重算每場一注、每日上限十注之 1u P/L 及注數；bootstrap 以場配對 4,000 次 seed 20260826，95% CI，報相對 w=1 的 LL、Brier、P/L 及相對市場 LL/Brier。報原模型−市場 ≥10pp、≤−5pp 兩組 outcome−預測殘差前後；分組固定按原始差距。歷史可用時間或輪次不足則只報可證明項目，不假裝係正式精選重播。
- 按 tennis-v1 要求對市場 LL 和 Brier、逐 family、校準／CLV／ROI／覆蓋及樣本功效把關；-08 更要求 LL 不差且配對 P/L 差 CI 全正，少落虧損注不證明 edge。網格多重比較及選參偏差令 dev CI 僅描述；不得以 dev 為 KEEP、不得改合約。

## Dev 資料可用性檢查（只讀，未跑績效）

只查 `match_date <= 2026-10-15`，DB `mode=ro`，PIT=1、WON/LOST、非 disputed：7,269 條，全部有目前開賽時間及 `recorded_at` 早於該時間，但 **0 條有 `priced_at`，0 條有 `pricing_evidence_json`**。現行 `store/ledger.py` 對未結算 `prop_key` 可覆寫模型機率及賠率而保留 `recorded_at`；舊 migration 用 `recorded_at` 推算 PIT。故 `recorded_at` 本身不能證明目前機率的定價時點或同最早兩邊快照對應。實際歷史版本是否曾被覆寫未知；不可直接假設全部錯或全部可靠。

因此依上面事前停止條件：**未跑 w 網格、選注 P/L、bootstrap 或殘差；未建議 w，無 KEEP／REJECT。** 未核實 MIN(id) 盤口映射及正式精選輪次重播。下一步由總指揮判斷能否找到帶時間戳的不可變歷史定價快照，或另行登記前向 dev／未用確認期；不可將舊 holdout 當新 dev。另須先做網球適用功效估算。w=0 僅市場參照，不代表投注 edge。
