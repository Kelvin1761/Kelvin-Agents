第二輪獨立覆核（唯讀，冇改任何檔、冇跑測試或 git）。整體比第一輪乾淨好多，但仍有 **3 個中嚴重度**問題（同 4 個低嚴重度細位），未到可以就咁上線。

---

### 發現嘅問題

#### 中嚴重度

1. **卡死網球夜班會打破自動維修告警去重，每 30 分鐘洗版發 primary Telegram**
   - 位置：[job_freshness.py]、[self_repair.py]、[self_repair.py]、[self_repair.py]、[self_repair.py]
   - 失敗情境：夜班行程卡死（冇報錯、冇結束）超過 4 個鐘後，`tennis_night_status` 回傳 `state="interrupted"` 及動態訊息 `note = f"夜班開始咗 {hours:.1f} 個鐘都冇完成紀錄，當中斷或者卡死"`。`self_repair.check_jobs` 將 `fresh.get("note")` 當成 `reason` 傳入 `_unknown()`，無其他錯誤行時直接寫入 `cause["message"]`。`_alert_details` 用 `message` 計告警指紋，但冇正規化「`X.X 個鐘`」；每 30 分鐘 `self_repair` 巡查一次，`hours:.1f` 由 `4.1` → `4.6` → `5.1` 每次變，導致 `old["fingerprint"] != fingerprint` 次次成立，同一個卡死夜班直到 26 個鐘過期前會不斷重發 primary Telegram（約 44 條）。
   - 附帶細位：[self_repair.py] 嘅 `severity` 映射表未加 `"interrupted"`，會跌落 `0`。
   - 嚴重度：**中**。

2. **網球夜班狀態檔用 `completed_at`（而非 `started_at`）對照共用 log，會吞走鎖超時 `giving up`（exit 75），且完成態冇驗 `started_at`**
   - 位置：[job_freshness.py]（連帶 [job_freshness.py]、[tennis_daily_schedule.py]）
   - 失敗情境：
     - 同一 launchd label 本身唔會並發兩個實例，但若有一班**人手**夜班（例如 22:50 補跑）揸住 `tennis_daily_schedule.lock` 超過 23:40，launchd 嘅 23:00 主卡班等鎖 40 分鐘後喺 23:40 寫低 `NIGHT 23:00: scheduler busy for 40 min; giving up.` 並以 exit 75 退出；到 23:45 人手班正常完成寫低 `state="succeeded"`, `started_at=22:50`, `completed_at=23:45`。`tennis_night_status` 拎 `max(found) = 23:40` 同 `at = completed_at = 23:45` 比較，`23:40 > 23:45` 為假，結果 `classify(..., 75)` 報 **`ok`（已自癒）**，吞走 23:00 主卡放棄。應該先核對 `started_at`（存在且 `<= completed_at`、`<= now + 300`），再用 `max(found) > started_at` 比較（同一班係先 `log("Starting NIGHT")` 向下取整到秒，再取 `_night_now()`，必定滿足 `log_start <= started_at`），年齡先繼續用 `at = completed_at`。
     - 另外當 `state != "running"` 時，`started_at` 完全冇解析或驗證；缺 `started_at` 或 `started_at > completed_at` 嘅壞狀態檔都會當可信。
     - 測試缺口：[test_job_freshness.py] 未測 `giving up` 行及上述先開後完重疊情境。
   - 嚴重度：**中**。

3. **NBA Bet Return 舊測試未隔離 `schedule.LOG_DIR`，有真實 12-24 log 時會污染並失敗**
   - 位置：[test_nba_bet_return_job.py] 及 [test_nba_bet_return_job.py]
   - 失敗情境：`run_day`（[nba_bet_return_job.py]）改為主動讀 `schedule.LOG_DIR.glob('run-*-pregame.json')`。新 fixture `production` 有 patch `LOG_DIR`，但原有 `setup_job` 冇 patch。舊測試 `test_missing_snapshot_is_normal_only_when_no_games` 用 `setup_job` 並寫死真實事故日期 `'2026-12-25'`：喺雲端／乾淨 worktree（冇 `logs/`）會綠，但只要 checkout 內 `nba_daily_auto/logs/` 存在 12-24 晚真實 `dormant` 正式班 log，`production_dormant('2026-12-25')` 會回傳 `True`，令 3 個 case 即刻爆紅（期望 `'no_games'` 變 `'dormant'`；`broken=True` 期望 `RuntimeError` 變 `'dormant'`）。（註：工作目錄內冇 `logs/`，此路徑係由程式碼推導，實際會唔會喺主 checkout 觸發視乎主 checkout 有冇存留 12-24 log。）
   - 嚴重度：**中**。

#### 低嚴重度

4. **`production_dormant` 未保護非 list／非 dict 嘅 `steps`**
   - 位置：[nba_bet_return_job.py]
   - 失敗情境：若最新 `run-*-pregame.json` 係合法 JSON 但 `steps` 唔係 list 或含非 dict 元素（如 `{"target_date": "...", "steps": [null]}`），`s.get(...)` 會拋 `AttributeError` 而唔係回 `False`；因 `production_dormant(day)` 喺 `reachable=True` 時亦照跑，會連累 ESPN 正常確認冇波嘅路徑一齊崩潰（仍屬 fail-closed，唔會誤放行）。另 line 106–112 嘅 `os.lstat(root)` 未驗非 symlink（原有 main 邏輯，若 `root` 係指向空目錄嘅 symlink 會當空）。
   - 嚴重度：**低**。

5. **`raw_golden._sample_results` 用真假值判「冇日期」，放行 `0`/`False`/`[]`/`{}`，亦未驗合法日曆**
   - 位置：[raw_golden.py]、[test_raw_golden.py]
   - 失敗情境：`if not (day := race.get("racedate")):` 將整數 `0`、`False`、`[]`、`{}` 都當成「冇 `racedate`」只印警告跳過，同 `20270101` 停機不一致；應只容許 `day is None or day == ""`。另 `\d{4}-\d{2}-\d{2}` 唔攔 `"2026-99-99"` 之類非法日曆日期。因唔會將壞日期寫入樣本且只係人手抽樣工具，影響有限。
   - 嚴重度：**低**。

6. **`wongchoi_paths.prediction_snapshot_dir` 對含 NUL 位元組嘅 `archive_relpath` 仍會漏出 `ValueError`**
   - 位置：[wongchoi_paths.py]
   - 失敗情境：若 marker JSON 寫 `{"archive_relpath": "hkjc/x\u0000y"}`，`Path(relpath)` 同前段路徑檢查都通過，去到 line 461 `target.is_dir()` 會拋 `ValueError: embedded null byte` 而非 `SnapshotArchiveOffline`。加檢查 `not isinstance(relpath, str) or "\x00" in relpath` 可收尾。
   - 嚴重度：**低**。

7. **`nba_3pm_bb/evaluate.py` 單線程用卻關咗 SQLite 線程檢查**
   - 位置：[evaluate.py]
   - 失敗情境：計劃寫明單線程用所以唔加鎖，但仍設 `check_same_thread=False`，令將來誤由多線程呼叫時唔會即刻 `ProgrammingError` 而係無鎖共享連線。如確為單線程，應刪去 `check_same_thread=False`（或改喺 `load()` 內建立連線）。
   - 嚴重度：**低**。

---

### 上一輪每點係咪真係修好

- **退款優惠狀態（`waiting`、`nothing_frozen`、21:00 舊 log、holder 競態、通知去重、`no_prediction`）**：**已拆走並修好**；改用「今晚 21:00 起最新一次正式班 `dormant` + `no_nba_games`」，且保留 `confirm_empty`、非空快照資料夾、搬走標記同結算錯誤保護。唯獨有上面 **#3（測試 `LOG_DIR` 洩漏）** 同 **#4（`steps` 型別保護）**。
- **網球夜班狀態檔鎖同暫存檔撞名**：**寫入鎖同 PID 暫存檔已修好**（全程持 `tennis_daily_schedule.lock` 寫開始同結束、40 分鐘逾時唔掂狀態檔、`test_night_status_is_only_written_while_holding_the_lock` 真測到 flock）；但 **#2（讀側用 `completed_at` 而非 `started_at` 比對 `giving up`）** 令鎖逾時偵測喺人手重疊情境仍會失效。
- **人手夜班喺 `self_repair` 被當事故**：**已修好**（改名 `process_start_token`、只遮 `errors`/`traceback`，端對端測試通過）；但新引入 **#1（卡死 >4 小時動態小時數打破告警去重）**。
- **`stderr` 寬限無限**：**已修好**（`succeeded`/`partial` 0 秒、有 `completed_at` 嘅失敗／中斷 60 秒、未完成 3600 秒，全部情境有測試）。
- **`raw_golden.py` 空日期／壞賽果檔**：**主問題已修好**（壞根結構、非 list `results`、非 `YYYY-MM-DD` 會停，唔會再將空日期／壞格式當 `< last` 混入樣本），只剩 **#5** 低風險真假值細位。
- **`wongchoi_paths.py` 例外類型**：**主問題已修好**（`null`/整數/陣列等全部統一轉 `SnapshotArchiveOffline`），只剩 **#6** NUL 字元細位。
- **`state` 值域、`OverflowError`、`sys.path` 重複、`self_repair` 驗證段 `note`**：**已修好**（除完成態 `started_at` 未驗，見 **#2**）。

---

### 未能由 code 證實／須本機核實

- 本機 Python 嘅 `sqlite3` 係咪支援 `json_valid(...)`（[2026-12-25-small-fixes.md] 已列為本機待查項）。
- 12-24 晚本機真實 `run-*-pregame.json` 格式係咪同 [nba_daily_schedule.py] 完全一致（程式碼對得上，但冇真 log 檔可核對）。
- 所有測試同 `./檢查.sh` 本輪未執行。

FIX
