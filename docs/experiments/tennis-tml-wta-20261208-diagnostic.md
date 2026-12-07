# TML WTA 發球數據診斷（2026-12-08；未完成）

現狀：只完成來源追查和只讀資料盤點；沒有接入、開關、模型重播或效果判決。

## 斷源

Sackmann ATP/WTA GitHub 來源凍結，README 紀錄最後匯入的 WTA 賽事週為 2026-05-18。現有 `src/tennis_wc/sources/ingest_sackmann.py` 的 `TML_LOW_TIER_URLS` 只列 Challenger、ATP qualifying 和 ATP main；`ingest_tml_low_tier_history` 固定傳入 ATP。TML 女子賽果在 `ingest_tennismylife.py` 是另一條結算路徑，沒有填到 `player_match_history` 發球特徵。README 中「TML carries no WTA」的說法與已提供的 WTA CSV 不符。官方 WTA stats 為另一條觀測路徑，先前直接接入候選被 EXP-20261026-04 拒絕，不可當成已批准定價輸入。

## 已查的範圍

以 SQLite immutable 模式只讀 `WongChoi-Archive/scratch/tennis-rebuild-20261105/baseline.db`，只查 2026-06-01 至 2026-08-27 的 ACTIVE WTA 球員視角歷史列；`ace_count` 和 `first_serve_points_won_pct` 同時非 NULL：

| 賽事週月份 | 總列數 | 有兩欄 | 覆蓋 |
|---|---:|---:|---:|
| 2026-06 | 1394 | 0 | 0% |
| 2026-07 | 2319 | 0 | 0% |
| 2026-08 至 27 日 | 902 | 0 | 0% |

該範圍來源為 composite 2770 列、tennisexplorer 1845 列。此表是球員視角列，不是去重賽事計數。

使用已下載的 `2026_wta.csv`，SHA256 `585d63782c1b247234314a9594d5bf3bf0000fcd373063891b260a47f435de72`，同樣只選賽事週 2026-06-01 至 2026-08-27。以勝負雙方各計一列，CSV 的 ace、first-in、first-won 三欄非空：六月 594/600（99.0%）、七月 362/364（99.5%）、八月 426/434（98.2%）。這是原始檔欄位非空比例，不是經數值驗證、身份配對、跨來源去重或模型 as-of 過濾之後的覆蓋率，亦不能與上表直接相減。

## 未完成與交接

- 網絡 DNS 無法解析 `stats.tennismylife.org`，web reader 亦未能讀取 robots.txt；尚未驗證允許抓取規則、ongoing CSV 的格式和內容。
- 直接加入 `player_match_history` 並非只影響發球：Elo、排名與多個歷史特徵均會讀取或衍生相關資料；現有身份建立及排名寫入亦有副作用。需設計完整隔離：開關預設關時，匯入及身份映射不能改變現役模型輸入；同時處理 Sackmann／TennisExplorer 同場重複、雙方身份和 ongoing／年檔更新，以及資料實際可知時間。
- 未有安全的已匯入比較庫，因此沒有「加入後」覆蓋率、未配對數、prop_tracker 改動行數或 log-loss。此 CSV 於 12 月下載，賽事週日期並非歷史發佈時間證明；不得以事後 CSV 假設當時已知。未碰 2026-08-28 起的 live holdout。
- 尚未實作 feature flag；未跑 model-regression-gate，沒有模型改善或 production 可用的結論。需要有可寫的大型凍結庫副本時，應用已掛載外置 scratch 並取得環境寫入權限；本 session 唯讀外置碟。

## 驗證

`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pytest -q -p no:cacheprovider`：713 passed。`./檢查.sh --quick` exit 0；AU/HKJC 數據合約各警告 stale baseline，相關比較不可信。這些測試只驗證現有程式，並非未實作的 WTA 匯入測試。

完整 `./檢查.sh` 曾開始執行，但其 AU daily auto 及 HKJC Wong Choi 測試受到中斷，不能視為完整 gate 通過；其餘 suite 仍由腳本繼續執行。
