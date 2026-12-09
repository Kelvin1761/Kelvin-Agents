# B16 機器負載診斷（2026-12-10）

時間為悉尼時間；觀察窗 12-03 00:00 至 12-10 00:00，不碰 holdout。控制目錄 `logs/` 為空；以下統計控制目錄 `runs/` 有完整 started_at、completed_at 的 1,124 個 manifest，按實際開始時間選取，包含鎖等待、失敗及跨午夜，並非純 CPU 時間。它不涵蓋所有 launchd jobs（例如各類 poller、備份及維護）；因此不能當全機 job 普查。launchd plist 指向 scheduler 下各自 logs，另核對 NBA 12-07 詳細 run JSON。`launchctl list | grep antigravity` 在本次環境無輸出，不能推斷實際服務狀態。

| manifest domain/mode | 次數 | 中位分鐘 | 最大分鐘 |
|---|---:|---:|---:|
| AU evening | 13 | 104.50 | 845.83 |
| AU morning | 29 | 43.79 | 401.33 |
| HKJC lineup | 151 | 1.99 | 158.68 |
| HKJC postrace | 9 | 11.88 | 190.21 |
| HKJC prerace | 34 | 41.88 | 254.42 |
| HKJC recovery | 266 | 0.01 | 34.28 |
| HKJC startup | 2 | 24.10 | 48.08 |
| HKJC watch | 28 | 0.03 | 146.84 |
| NBA health | 7 | 0.03 | 0.04 |
| NBA postgame | 523 | 0.02 | 103.61 |
| NBA pregame | 46 | 6.45 | 304.63 |
| NBA startup | 2 | 4.09 | 5.77 |
| Tennis card | 7 | 50.50 | 200.62 |
| Tennis daily | 7 | 46.13 | 78.62 |

未列 job 無可比 manifest 耗時，不能假設為零。高頻 poller 的 not_due／dormant 令中位數偏低，blocked 包括鎖等待；長耗時亦不一定是計算。

## 重疊和峰值

```text
12-06 10:41:09  manifest 同時未結束最多 9 個：
 AU evening ────────────────────────────┐
 AU morning ────────────────────────────┤
 HKJC prerace、lineup、postrace、watch ──┤ 9（其中 4 個 blocked）
 NBA pregame、health ────────────────────┤
 Tennis card ────────────────────────────┘
12-07 18:35     NBA postgame 18:30–20:14
                Tennis daily 18:14–19:33（同時進行）
```
這是 manifest 區間重疊，不證明同時佔用 CPU；嵌套任務和其他未記錄 jobs 亦未計。`~/Library/Logs/mac-housekeeping/perf.jsonl` 窗內 1,691 次取樣，最高 load1 114.02（12-03 18:14，當時前列 Claude、fseventsd、deleted_helper）；最高 swap 7.26 GB（12-03 04:00）。12-07 18:52 swap 4.16 GB、19:02 6.38 GB，前列有多個 Python；取樣是瞬間觀測，不可證明是哪個 job 引起，swap 是使用量並非 RAM 上限。

## 三個優先瓶頸／疑點

1. **12-07 NBA 部署失敗長等**：`run-20261207-164007-postgame.json` 16:40:07–16:58:20（18分13秒），incremental_results 16:40:16 後報 `cloudflare_deploy_failed`；另一 run 14:43:52–15:04:01 約 20分08秒。這是 deploy 呼叫附近的整段時間，不是已證實 wrangler 上載時間。`deploy.sh` 依次用排程 snapshot 或下載 live snapshot、`generate_static.py`、guard、`npx wrangler pages deploy`；wrangler 輸出整段暫存至結束，缺分段時間戳，無法判定哪段或 publication lock／網絡等待。不要實際 deploy 作測試。
2. **NBA settlement 查找／I/O 疑點**：18:30:48 reflector 結束至 18:42:21 settlement 完成相差 11分33秒，包含兩步之間未記錄的工作，非精確函數 profile。程式先 freeze，再 `record_settlement_for_event`；後者 `_latest_decision_for_event` 每次掃全 prediction 和 decision JSON。當前分別 3,154 和 3,154 個；數量是現在值，不是 12-07 歷史值。隔離合成 fixture 的 cProfile：3 次 freeze 共 0.011 秒（測試通過），`python -X importtime` 模組載入累計 25.8ms；小樣本未涵蓋真實 evidence 全量查找及當時 swap，不能證明掃描就是 11 分鐘原因。
3. **其他長段及壓力重疊**：同一 NBA run settlement 後到 market_ledger 完成 26分03秒，再到 forward_tracker 失敗 26分30秒、post_review 前一步至完成約 14分鐘；逐項只有完成 timestamp，不能排除等鎖／其他未記錄工作。長期 AU evening 最高 845.83 分鐘，12-06 與多項工作重疊，需按步驟再量度。高 swap 與長耗時同時出現，但尚未建立因果。

## 建議（不改排程）

- 先加單調時鐘分段記錄 publication lock 等待、snapshot fetch／生成、guard、wrangler subprocess 及 live verify；記錄大小、退出狀態，避免輸出 secrets。settlement 分 freeze、decision 查找、hash、append；ledger／forward 同樣加計時及 RSS。用相同環境重測先定根因。
- 總指揮評估將非時效性 AU evening、備份、週報及 research 與 NBA／Tennis 高峰錯開；先確認實際完成時間、依賴和恢復窗口，再改 plist。現有 04:00 backup、04:30 AU sectionals、03:20／05:20 durability 亦要先量度，不能只按名義開跑時間判碰撞。
- 對全量 decision 查找研究可驗證、可失效的索引／cache，確保 append、損壞、並發及最新 decision 語義不變；先以隔離資料測試正確性及全量冷熱效能，再決定。研究／離線重算符合資料上傳規則時可移 Colab；日常生產和敏感證據留本機。現階段無足夠證據安全改效能碼。
