# NBA 統一注單 PR4b 共用 ledger／settlement 設計（Astra 2026-12-16，Opus 採納；4b-1 → 4b-2 → 4b-3，切換留 PR5）

已核對總綱及現有四條路徑，HEAD 同本機 `origin/main` 均為 `f3122d3b`。

## 1. 最細切法

**同意第一步只做 shadow 寫入＋對帳，所有正式讀取維持原狀。**

| PR | 範圍 | 零行為改變驗收 |
|---|---|---|
| 4b-1 | ledger、四個舊帳 adapter、shadow 決定及舊結算鏡像、對帳報告 | golden replay、舊輸出一致、注入寫入失敗後 run 結果不變 |
| 4b-2 | settlement 獨立由原始證據重算，與舊結算雙讀比較 | 四類逐注逐日零差異，補齊邊界測試 |
| 4b-3 | 新帳產生相容 tracking／ROI 投影，只供比較 | Dashboard、ROI、停損、forward 入樣名單一致 |

正式讀取切換留 PR5，逐策略開關。4b-1 鏡像一致只證明搬運正確，未證明結算正確。

## 2. 介面及狀態

`ledger.py`

- `append_decision(root, decision)`、`append_settlement(root, event)`、`project(root, day, as_of)`。
- 決定凍結總綱全部欄位，另存 `legacy_id、tracking_kind、roi_scope、schema_version`。歷史缺值留 null，記原因。
- `slip_id` 用日期、策略版本、莊家、業務槽位產生。SGM／精選／LB 按場，Return 按日及腿數。另保留舊帳日卡唯一限制，包括空卡。
- `evidence_hash` 用 canonical JSON SHA256，涵蓋原始快照、腿、報價及來源摘要。排除寫入時間。同 key 同 hash 跳過，異 hash 報衝突，禁止覆寫。

`settlement.py`

- `settle(decision, evidence, as_of)` 純函數。結算 key 為 `slip_id + evidence_hash`，新證據追加事件，保留前一事件引用。驗證賽果 SHA、時間、actual 及腿身份。
- 普通 SGM／LB 優先序為 `void > unpriced > lost > pending > won`。失腿兼 pending 已判輸，後補 void 可作廢。
- Return 優先 void，再 pending，齊腿後判 won／one_miss／lost。保留舊 `void_refund` 映射。經 `payout.profit` 分算純收益、七折、現金。
- 精選按實績及原 OU 線結算，確認撤盤永久 void，轉線不作廢。遲於開波報價拒收，LB 暫時報價失敗容許重試，已凍結決定不補價。NO_BET 獨立保存。

## 3. 寫入與隔離

用 `nba_market_ledger.ledger_root()`，預設 `~/WongChoiData/NBA_Market_Eval/slips/v1/`，分 `decisions/日期.jsonl`、`settlements/日期.jsonl`、`reports/日期.json`。

接 production／partial 已驗證發佈、LB `_write_once` 後、Return `publish_frozen`、撤盤檢查及 postgame `_settle_market_ledger` 後，包括已歸檔重跑。

舊寫成功先寫 shadow。逐日 flock、限時、鎖內去重、報告原子替換。獨立捕捉 import、寫入及 logging 例外，只記 warning，下一輪由舊帳補漏。Dashboard reader 禁止寫入。

## 4. 對帳及監控

以 `export_tracking` 四類輸出及 Return 原始 RECORDS 為基準。逐注比集合、重複、腿序、價、版本、原因、狀態、盈虧。逐日按策略／莊家分桶比注數、中、各狀態、本金、盈虧、ROI。沿用舊 rounding，金額精度一致，浮點容差 ≤1e−9，其餘零差異。缺來源列 incomplete，禁止當通過。

建議 golden 全過兼連續七個有效賽日零差異先考慮切換。`健康.sh` NBA 段報差異、漏日及過期。沿用現有 postgame，毋須新增 `job_freshness.REGISTRY`，亦毋須開模型 forward arm。

## 5. 主要風險

- 12月2日起 `nba_tracking.py:541` 實際跳過所有非 production SGM，與 AGENTS 所述朝早可補首注有出入。遷移先跟現行 code，請總指揮另判。
- 保留歷史 morning update、research fallback、partial 日卡、no_prediction 排除及跨版本隔離。SGM tracking 與研究 combo ROI 不可混用。
- 新舊帳共用同一結算結果會造成假一致，4b-2 必須獨立重算。

**零改檔，未跑測試、replay 或實帳對帳，未碰 holdout。**