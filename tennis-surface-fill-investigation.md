# 網球場地缺口調查（2026-12-22，診斷；未接線）

## 資料及口徑
唯讀 `file:/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro&immutable=1`（2026-12-22 讀；資料庫 2.3GB，無 WAL）；沒有讀賽果。每場去重：`predictions` 或 `market_predictions` 的 `model_probability IS NOT NULL`。分類優先賽事名／level 的 UTR、ITF/Futures、Challenger，其餘用 matches.tour；UNKNOWN 保留，不強行歸類。日期是 matches.match_date，最近 60 日為 2026-10-24 至 2026-12-22 包頭尾。surface 採當前 `tournament_levels` 有值優先再最新 id；round 採當前 matches，空字串、NULL、UNKNOWN 當空。這是**現時資料庫狀態，不是當時定價封印**，不包括 `historical_fixture_surfaces`，不可視作 PIT 或真實封印覆蓋率。比賽及賽事名計數非獨立樣本。

各格 `surface有值/總場數；round有值/總場數`：

|組別|9月|10月|11月|最近60日|
|---|---|---|---|---|
|ATP|92/92；75/92|130/135；122/135|8/9；8/9|8/9；8/9|
|WTA|51/100；58/100|166/226；183/226|20/37；28/37|91/129；101/129|
|Challenger|2/161；1/161|0/252；5/252|0/581；21/581|0/954；49/954|
|ITF|0/908；0/908|0/762；0/762|0/1130；0/1130|0/2356；0/2356|
|UTR|0/307；0/307|0/232；0/232|0/441；0/441|0/1093；0/1093|
|UNKNOWN|114/119；0/119|無|1/17；0/17|1/17；0/17|

同口徑按 matches.source_provider：9 月 Sportsbet 1554、composite 133；10 月 1302、305；11 月 2180、35；12 月 1–22 日 1904、0。這是樣本構成改變，**未證明來源改版或故障**；分級數據顯示 Challenger/ITF/UTR 缺口至少由 9 月起存在。上述 metadata 可能事後更新，日期之間非歷史快照比較。

## 寫入及已有來源
`ingest_odds._create_provisional_match_for_odds` 用 Sportsbet 賽事名建立 tournament；`sportsbet_competition_meta` 非已確認賽事 surface=None，`sportsbet_round_label` 只接受完整輪次標籤，無就空；`fixture_versions.upsert_fixture` 寫 matches.round。其他 fixture 由 `ingest_matches` 寫。場地存在 `tournament_levels`，由 `upsert_tournament` 及 `confirmed_metadata` 更新，並非 matches 欄位。`confirmed_metadata` 依次用 curated、tennis-data 舊賽事索引、Sportsbet 名稱級別；Challenger 另以 Sackmann/TennisMyLife 舊季準確名稱推斷，寫日別 `historical_fixture_surfaces`，現時 props 可在 as-of 讀此表。歷史資料推斷不等於本屆賽前確認，尤其同城多站、年度及室內外切換。

最近60日同一 priced cohort，不同 `(tour, tournament name)` 作分母：現有 `tennisdata_competition_meta` 名稱候選匹配 ATP 0/3、WTA 3/21、Challenger 0/82、ITF 0/188、UTR 0/45、UNKNOWN 0/4。這只是靜態索引匹配，非賽前證明或正確率；未計 curated、historical 與外部日曆。舊記錄 `EXP-20261113-50` 的 2026-08-20 起 Challenger 218/232 賽事日配到 Wiki 賽程，295/295 場同 TennisMyLife 一致；舊研究口徑不同，且非本次 30 個賽事抽查，不能外推。今次未完成獨立 30 賽事核對、未測全部免費來源的本屆賽前可用率，也未證明來源改版時間。

## 隔離候選與下一步
`calendar_surface_candidate.py` 僅接受外部提供、明確本屆賽事 key、tour、起訖日、場地、室內外、來源 URL、帶時區首次觀察時間；`enabled=False` 預設拒絕，無網絡、快取寫入或定價接線。多候選衝突、跨年度、時戳晚於決策、缺室內外等拒絕。URL 與 event key 的真偽須由後續採集及人工核對，函數本身不驗證。建議以免費本屆官方賽程／舊研究 Wiki 賽程為候選，保存原始內容、網址、抓取時間及不可覆寫版本；人工維護確切 provider 賽事 ID 對應本屆 event key，禁止城市／模糊名稱獨自決定；舊季 Sackmann/TML 僅當候選，不能確認今季。缺可證明賽前取得的本屆觀察就留空。先按預定抽樣核對 30 個不同賽事（包含多站、換場、室內硬地及草／泥），報未知及錯配分母，再量各類覆蓋。

**會影響入分**：如果日後接入模型，surface Elo 和發球 profile 會變，勝負機率及所有依賴它或發球模擬的 7 family 均可能變：player_total_games、player_win_a_set、first_set_winner、player_first_set_match、player_first_set_game_handicap、player_game_handicap、player_set_handicap；實際變化待量度。目前沒接線，定價沒有改。

要量度必須先在隔離候選樹實作 PIT 接線、用賽前已保存本屆日曆資料和同一 dev 凍結 DB（避免 holdout；只小窗口），以相同樣本跑：
```
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/tennis_rebuild/replay.py --src <baseline-src> --db <dev-db> --start <dev-start> --end <dev-end> --out <baseline.json>
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/tennis_rebuild/replay.py --src <candidate-src> --db <dev-db> --start <dev-start> --end <dev-end> --out <candidate.json>
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/tennis_rebuild/replay.py --diff <baseline.json> <candidate.json>
```
該 harness 未適配此候選，目前兩樹都不會啟用；接線與評估需另行設計及獨立覆核。對齊 earliest pre-match odds、同一 snapshot，按 family、tour 量價格／樣本覆蓋並走預先登記 dev walk-forward；未作 KEEP/REJECT。
