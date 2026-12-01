# EXP-20261130-01 — WTA 官方發球數據恢復：評估受阻

狀態：NEEDS MORE TESTING；2026-11-30。候選 `71952a2608992f17635ec09e321a950c98857f02`；參考 `origin/main` `d1895c297a4cf482d7de4709445b24cddc1910de`（開始時）。不使用 holdout，不改生產資料。

## 已查及限制

- 外置碟 `/Volumes/Kelvin Hardisk 1` 已掛載，但本 session 可寫範圍不包括該碟。指定 scratch 目錄已存在；不能在其內寫 DB 副本或實驗輸出。因此未執行 SQLite backup、重播、WTA 網絡補數或績效評估；不是零變化。重播前後變化行數、WTA 比例、方向及幅度均未知。Brier、log loss、按日配對 bootstrap CI、市場差距均未量度。
- 唯讀查詢生產 DB `tennis_wc.db`：`wta_match_stats` 1,314 行，match_date 2026-10-08 至 2026-11-04，fetched_at 2026-10-16 至 2026-11-05。這是查詢時的表概況，不是可用於某一筆定價的行數。
- `model/serve.py` 的 `_wta_stats_where` 對超過 13 日的 match 無條件放過 fetched_at；較近紀錄才要求 fetched_at 早於傳入截止時間。因此後補資料可能被過去重播使用。尚未逐筆追蹤實際被使用的行，不能宣稱實際洩漏數量或 PIT 通過。
- 寫入時 upsert 會覆寫 fetched_at；`serve_return_profile` 的 `history_ids` 排除 WTA 表行，令逐筆來源追蹤更困難。須另驗定價截止時間是否早於賽事開始、對應最早賠率快照。
- 已有 [EXP-20261026-04](EXP-20261026-04-tennis-wta-fresh-history.md) 對另一批資料上的直接接線判 REJECT，不能直接代替今次比較；其文件亦指出歷史回補不是實盤 PIT 證據。

## 續做

在有權寫外置 scratch 的環境，先用 `sqlite3 -readonly /Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db ".backup '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/wta-20261130/copy.db'"` 凍結副本；保留不變 baseline 副本，同一副本分別以 main 及候選執行 `docs/experiments/patches/tennis_rebuild/replay.py`（容差 1e-9）。再對另一副本以 `DATABASE_URL` 明確指向副本執行 `ingest-wta-stats --since 2026-11-05`，重跑比較。不得將回補後重播當作證明歷史可取得；須逐筆核對 match_date、fetched_at、定價時間及來源版本，以最早賠率快照配對已結算 props，報覆蓋、Brier、log loss、市場差距及按日配對 bootstrap CI。未有證據前不建議執行生產補數或部署；最終判決由 Claude 作出。
