# 網球 DB 精簡初步方案（2026-12-11）

未量度：指定 `tennis-wong-choi/tennis_wc.db` 不在此 worktree，無一致性唯讀副本；每表及 index 大小、壓縮比和可節省 GB 均未知。不要將 3.3GB 或任何比例當成節省量。用 SQLite backup 在獲授權環境建立包含 WAL 的一致性副本，再對副本執行 `python3 tennis-wong-choi/scripts/db_size_readonly.py <副本>`；輸出是 dbstat 的 table 和 index 各自佔用頁數，並非單純 row payload。dbstat 不可用時對副本用 sqlite3_analyzer。腳本 immutable 模式要求副本完整、無待合併 WAL；切勿指向正在寫入的正式 DB。

現有 `src/tennis_wc/store/maintenance.py:25` 已將過期且非最新的 match_history 原文交給 hash 驗證的壓縮 archive，保留 ID、時間及內容；`:52` 同樣處理舊 feature snapshots。sportsbet/odds 被明確排除，因 backfill 要掃全部原文。先在副本 dry-run 和統計壓縮前後 bytes，避免重複計算已壓縮資料；釋放 freelist 不等於縮小檔案，後續 VACUUM 要另計空間、鎖和備份風險。

候選：擴展現有 archive 至其他 JSON，保留原始 bytes、ID、時間及 hash，統一 read_payload；先列出所有直接 SQL 和外部腳本，逐一轉換，不能只改一個讀取層。重點：`store/ranking_reads.py:105`（長度及原文）、`select/visible_price.py:31`、`sources/ingest_odds.py:839` 及 `:919`、`model/features/feature_builder.py:55`、`store/odds_source_reads.py:27`、`monitor.py:131`，以及 `scripts/backfill_match_start_times.py`。必須保留回測最早快照 MIN(id) 語義、完整內容與時間，執行 `docs/experiments/patches/tennis_rebuild/replay.py` 和讀取回歸比較，不能以最新值替代；未跑 replay，兼容性未證實。

`market_odds_snapshots` 仍由 `pricing/quotes.py:36`、`store/markets.py:56`、`model/features/feature_builder.py:356`、`publish/weekly.py:22` 等讀取，勿直接搬走。`closing_odds_snapshots`、`clv_tracker`、`combo_tracker`、`market_predictions` 的歷史可考慮獨立外置 SQLite；先核實生產和所有歷史腳本無寫入、依賴及外鍵，搬遷後所有歷史查詢顯式 attach 並處理外置碟離線，不可靜默當空。跨 DB 外鍵、原子性、備份與還原須另設計。表大小未知，節省上限最多是實測 table + index 頁數，實際還要扣 archive 和主庫剩餘頁；不建議現在搬移或估算收益。

## 實測（Opus，2026-12-11，`db_size_readonly.py` 對生產 DB `mode=ro&immutable=1`）
page_size 4096 × 817,034 頁 ≈ 3.35GB，freelist 9,365。最大：`raw_api_responses` 1.50GB、`feature_snapshots` 0.70GB、`predictions` 0.23GB、`player_match_history` 0.10GB、`market_predictions`（歷史，唔再寫）0.09GB。
`raw_api_responses` inline 原文：match_history 425MB（1,489 行）、ranking 423MB（881 行）、ranking_source_evidence 418MB（310 行）、odds 124MB。現有 `maintenance.py` 只壓 match_history（>7 日、非最新）；**ranking／ranking_source_evidence 共 ~0.84GB 完全冇壓**，係下一步最大目標（要先列晒讀取點同過 replay）。`feature_snapshots` inline 670MB／20,158 行。
