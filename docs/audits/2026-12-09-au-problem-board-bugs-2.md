# AU 問題板第二批：核實紀錄（2026-12-09）

## 範圍與限制

只讀 `bugs/registry.json`、2026-12-01 至 08 調查 `findings_kept` 及下列賽日檔；按登記冊 regex 和 types 直接比對，未模擬問題板嘅優先分類或每日去重。直接命中分別 44／24／47／14 條；登記冊計數 44／22／17／10。兩者係發現數，**都唔係馬匹或場次故障率**，同一發現可命中多個 regex。以下比例只描述逐案抽查，不能外推。每日摘要未逐條核對；未做全面受影響比例或全部 129 條人工判讀。賽日檔係歸檔資料，不保證仍係不可變賽前快照。

## AU-DISTANCE-MISMATCH

- 真顯示歧義，所查 1/1 例。case_ref：2026-12-01 Bendigo R3 #1；claim：同程 0-0-1、分段 0-1-0 互相矛盾。歸檔 `12-01 Race 3 Facts.md:31,40-41,71`：同程一場季軍，分段一場 (0-1-0)；Formguide:35 記 1000m 第三。`.agents/scripts/inject_fact_anchors.py:2006-2043` 第二格係二、三合計，第三格係其餘，唔係勝亞季；按距離段而非精確同程。AI 將兩種定義當相同，得出錯誤數據錯判，但輸出冇標示格式係真可讀性缺陷；其他 claim 未核實。
- `_distance_score` 用精確同程 Facts 記錄，並非此分段（`au_racing_engine/engine_core.py:2790`）；Facts 仍被 `data_prep.py:1082-1083,1525-1535` 讀取，唔可假定所有下游冇影響。擬議補充格式說明只存 `docs/experiments/patches/au_problem_board_2/AU-DISTANCE-MISMATCH.patch`，未套用；數字及原本行不變，預計分數零變動，仍須實際全鏈驗證。patch 內有真例 fixture；隔離執行同一 fixture 成功，`git apply --check` 成功，未在正式工作樹套用或跑完整套件。

## AU-PACE-SETTLE-CONFLICT

- 已查 1/1 例屬兩個預測來源分歧，未證實抽取錯誤。case_ref：2026-12-01 Bendigo R5 #4；claim：official_settle=1 但 closers 同近仗 8、6、11 矛盾。`12-01 Race 5 Facts.md:11-16` 顯示 official=1、our=7.2、blended=5、style=後上；`12-01 Race 5 Formguide.md:264,278,284,290` 原始 SpeedPos 1，近三仗 8、6、11。`.agents/scripts/inject_fact_anchors.py:401-414,1867-1950` 確認前者係 Sportsbet 預測，跑法係歷史證據，兩者並非同一觀測；分歧不能單憑近績判錯。此一例 1/7 馬官方定位與後上分類衝突，並非全場或全期間發生率。其他 claim（例如分組被 engine type 覆蓋）未逐案驗證，不可整體關閉。

## AU-PACE-UNCLASSIFIED

- 已查 1 場：2026-12-01 Bendigo R4，claim 步速未明、無領放。`12-01 Race 4 Facts.md:4-16,467,514,560` 顯示 4/10 unclassified，其中 #12、#14、#15 均只有 1 場跑位證據；Sportsbet Formguide 有 SpeedPos（同一 Facts:13），屬免費來源，但它係另一種預測，唔等於已證實領放跑法。`inject_fact_anchors.py:1656-1714,1793-1812,1867-1912` 明定樣本少或多變不硬分類，無 leader 回「未明」。此例屬現有保守規則，未證實 bug；能否安全使用其他來源及真實覆蓋率未研究。無變更規則。

## AU-CLASS-MISSING

- 已查 1 場代表例：2026-12-04 Darwin R2 #1（調查亦提及 #4）；claim：Formguide `Class: -` 令 class_score 60。`12-04 Race 2 Formguide.md:15` 確有 `Class: -`，但 `Racecard.md:1` 有今場獎金 $25,800，#1 上仗 `Formguide.md:23` $30,000。`class_rating.py:49-65` 同 `engine_core.py:2438-2450,2595-2603` 顯示級數分按生涯出賽、上仗表現、今場與上仗獎金比例計，並非讀該 `Class:`；25,800/30,000=0.86，不觸發 ≤0.7 降班。60 並不證明缺班次造成 fallback，這項因果判斷屬 AI 誤判。班次欄空缺本身及其他例子嘅來源覆蓋未全面核實；不可推斷其餘例均誤判。

## 驗證與交接

- 未改評分／排程／生產資料；無碰 holdout。距離 patch 僅供 Sol 審核，未評估其餘下游文字解析，未做正式 A/B。
- `golden_scoring.py --platform au`：120/120 一致。AU 測試目錄：`au_racing/tests` 82、`au_wong_choi_auto/tests` 1620、`au_daily_auto/tests` 601 通過。
- `./檢查.sh --quick` exit 0；AU 數據合約提示 baseline 引擎 fingerprint 已過時，比較不可信，未校準。未跑全量 `./檢查.sh`。
- 未完成：四項全量樣本及每項代表性核查、真實受影響比例；未核實所有潛在真 bug 或免費來源覆蓋。應由總指揮決定是否繼續擴樣；任何評分輸入變更須獨立審核及原有模型 gate。
