以下係今次 diff 相對 `main` 嘅獨立只讀覆核結果。所有發現均由靜態讀碼驗證（未執行 git 或測試）。

---

### 🔴 高嚴重度（High）

1. **`waiting` 狀態令 `self_repair` 完全吞走 `nba-wong-choi.bet-return` 後續啟動崩潰**
   - **位置**：[job_freshness.py](file:///Users/imac/wt/rx-lock/.agents/scripts/job_freshness.py)（diff `FAILED_STATES`／`HEALTHY_STATES` 及 `_classify_base` 約 L1152）、[self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L845-L866)
   - **具體失敗情境**：
     - 21:50 `bet-return` 因未開盤寫低 `status="waiting"`（退出碼 0）。
     - 22:20 `bet-return` 啟動崩潰（例如 import／語法錯，退出碼 1，寫 traceback 去 `launchd-bet-return-error.log`，未寫新 `run-*-bet-return.json`）。
     - `job_freshness.check()` 回傳 `fresh=True, state="waiting", current_run_evidence=False`。
     - 喺 `self_repair.check_jobs()`：因為 `"waiting"` 既唔喺 `HEALTHY_STATES` 又唔喺 `FAILED_STATES`，L845 `uncertain` 計出 `False`（跳過 L852 告警）；跟住 L863 `state not in FAILED_STATES` 為 `True`，直接 `continue`。成個 `exit_code=1` 崩潰被靜靜吞走長達 28 個鐘，唔建事故、唔發 Telegram。
     - 同時 `job_freshness._classify_base` L1152 喺檢查 `current_run_evidence`／`exit_code` 之前就返回 `warn`，用舊嘅「等緊 Sportsbet 開盤」掩蓋新崩潰。

2. **網球夜班狀態檔冇受鎖保護兼共用固定 `.tmp`，重疊執行可損毀或蓋走崩潰**
   - **位置**：[tennis_daily_schedule.py](file:///Users/imac/wt/rx-lock/tennis-wong-choi/scripts/tennis_daily_schedule.py)（diff `_write_night_status`、`temp = path.with_suffix(".tmp")` 及 `_night_run`）
   - **具體失敗情境**：
     - **鎖外覆寫**：`_night_run` 喺 `_lock()` **之前**先寫 `state="running"`；而 `finish()`（正常完成同 `except BaseException` 兩條路）都放喺 `with lock:` **之外**（已經放鎖之後先寫完成狀態）。
     - 若 21:00 夜班跑過 23:00（或人手 `--night` 同排程重疊）：21:00 完咗 `night()` 離開 `with lock:` 放鎖 → 等緊鎖嘅 23:00 即刻攞鎖、寫 log `Starting NIGHT 23:00` 同 `work_started_at = T` → 21:00 先執行鎖外 `finish("succeeded", 0)`，以 `completed_at = T + 0.01s` 覆寫狀態檔。之後就算 23:00 被殺（SIGKILL），狀態檔時間新過 log 嘅 `Starting NIGHT 23:00`，`job_freshness` 會當 23:00 成功。
     - **共用 `.tmp` 競態**：`_write_night_status` 用固定檔名 `tennis_night_status.tmp`（唔似 `self_repair.py`／`scheduler_runtime.py` 帶 PID）。兩個行程同時寫（23:00 鎖前初寫 vs 21:00 鎖後 `finish`）會互相 truncate 或 `temp.replace` 報 `FileNotFoundError`。

3. **`missing_snapshot()` 忽略 `games_blocked:...:nothing_frozen`，將分析驗證失敗吞成 `waiting`**
   - **位置**：[nba_bet_return_job.py](file:///Users/imac/wt/rx-lock/.agents/skills/nba/nba_daily_auto/nba_bet_return_job.py)（diff `missing_snapshot` `errors` 解析段）；對照 [nba_daily_schedule.py](file:///Users/imac/wt/rx-lock/.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py#L1906-L1923)
   - **具體失敗情境**：
     - 當日有兩場 `A_B`、`C_D`。`game="all"` 回傳 `A_B` 未開球員盤（`orchestrator` step 寫 `status="waiting"`、`waiting_games=["A_B"]`），排程轉單場跑 `C_D`。
     - 凍結部分快照時，`_freeze_partial_snapshot` 發現 `C_D` 過唔到 `validate_analysis`（例如 `[FILL]` 殘留、報告太細、欠 SGM 報告），寫 `prediction_snapshot: partial_blocked` 並回 `None`，主排程拋出 `games_blocked:A_B:nothing_frozen`。
     - `missing_snapshot()` 只切 `error.split(':')[1]` 攞 `A_B`，完全唔理 `:nothing_frozen`（亦唔理 `run['errors']` 內其他非 `games_blocked:` 錯誤），判 `missing <= unopened` 為 `True`，將真驗證故障降級為 `SnapshotWaiting('markets')`（退出碼 0、報黃）。

---

### 🟠 中嚴重度（Medium）

4. **21:45 正式班冇開工／撞鎖跳過時，用 21:00 舊 `waiting` log 誤報「今晚正式班已經跑晒」**
   - **位置**：[nba_bet_return_job.py](file:///Users/imac/wt/rx-lock/.agents/skills/nba/nba_daily_auto/nba_bet_return_job.py)（diff `missing_snapshot` `now < last` 判斷）
   - **具體失敗情境**：
     - 21:00 正式班跑完，因 `A_B` 未開盤寫 `status="partial", waiting_games=["A_B"]`。
     - 21:45 正式班因為 `skipped_locked`（見 [nba_daily_schedule.py](file:///Users/imac/wt/rx-lock/.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py#L2849-L2855)，唔會寫 `RunLog`）、launchd 漏觸發或 `RunLog` 前崩潰而冇新 log。
     - 21:50 `bet-return` 見 `now >= last`（21:45），`_production_run` 撈返 21:00 嗰份 log，`missing_snapshot` 冇核對該 run 係咪 `>= last` 開工／完成，直接回 `SnapshotWaiting('markets', '...今晚正式班已經跑晒...')` 兼通知 Kelvin「唔係系統壞」，掩蓋 21:45 補抓根本冇跑過。

5. **`missing_snapshot()` 檢查 `holder` 有 TOCTOU 競態及舊死 holder 誤報真故障**
   - **位置**：[nba_bet_return_job.py](file:///Users/imac/wt/rx-lock/.agents/skills/nba/nba_daily_auto/nba_bet_return_job.py)（diff `missing_snapshot` `holder = schedule.read_holder(...)` 及 `gone = ...`）
   - **具體失敗情境**：
     - 上一次已完成嘅 `postgame`（21:30）留低 `.lock.holder`（`alive=False, since=21:30`）。
     - **競態**：`bet-return` 先 `read_holder()` 讀到 21:30 死 holder；下一毫秒延遲開工／人手重跑嘅正式班攞鎖、寫新 holder 同 `run-...-pregame.json`（`status="running", began=21:50`）；`bet-return` 再讀 `_production_run()` 見到 21:50 `running`，但用 21:30 舊 holder 嘅 `not holder['alive']` 判 `gone=True`，誤報「正式班可能中斷咗」。
     - **寫檔靜默失敗**：[scheduler_runtime.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/scheduler_runtime.py#L78-L85) `write_holder` 設計上會吞 `OSError`；若新正式班寫 holder 失敗，舊死 holder 會令成個正式班執行期間都誤報故障。`not holder['alive']` 應先確認 holder 屬於同一次 run（例如 `mode == 'pregame'` 且 `since` 接近 `began`）。

6. **網球夜班欄位名 `process_start` 同 `self_repair_triage.running_evidence` 合約不符，人手跑夜班會誤報事故**
   - **位置**：[tennis_daily_schedule.py](file:///Users/imac/wt/rx-lock/tennis-wong-choi/scripts/tennis_daily_schedule.py)（diff `"process_start": _process_start()`）、[self_repair_triage.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair_triage.py#L94-L97)、[self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L831-L858)
   - **具體失敗情境**：
     - 人手喺 launchd 之外行 `tennis_daily_schedule.py --night ...`。運行期間 `launchctl` 報 `running=False`，`job_freshness` 用 `process_start` 確認行程仲生、回 `state="running"`。
     - `self_repair.check_jobs()` 視作 `running_leftover=True`，呼叫 `running_evidence(data, ...)`；後者只讀 `manifest.get("process_start_token")`，搵唔到而回 `"unknown"`，導致 `self_repair` 對運行中嘅人手夜班誤開事故及發 Telegram 告警。
     - **修補注意**：唔可以直接喺 `tennis_daily_schedule.py` 將 key 改名做 `process_start_token` 再整份過 `run_log.redact_all()`，因為 [run_log.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/run_log.py#L28) `_KEY_ONLY` 會把所有 `token` 結尾嘅 key 值遮成 `"[redacted]"`（應由 `running_evidence` 兼認 `process_start`，或者只遮 `errors`/`traceback`）。

7. **`job_freshness.py` 對 `tennis-wong-choi.night` 嘅 `stderr` 寬限 `grace` 過寬（`float("inf")` 與 `succeeded` 60 秒）**
   - **位置**：[job_freshness.py](file:///Users/imac/wt/rx-lock/.agents/scripts/job_freshness.py)（diff `grace = (60 if night.get("completed_at") else float("inf")) if night else 0`）
   - **具體失敗情境**：
     - 21:00 夜班被殺（`completed_at=None`，`state="interrupted"`），之後 23:00 或第二晚起動崩潰寫新 traceback 到 `launchd.night.stderr.log`。因為 `grace = float("inf")`，`stderr.mtime > mhit[0] + inf` 永遠 `False`，`current_run_evidence` 永遠 `True`，`self_repair` 唔會切入 `historical` 路徑去抽新啟動崩潰嘅 stderr。
     - 正常 `state="succeeded"` 唔會喺寫完狀態檔後再印 uncaught traceback，卻同樣獲得 60 秒寬限；60 秒內重跑／kickstart 啟動崩潰會被誤當已自癒。

8. **`raw_golden.py` `_sample_results()` 遇 `"racedate": ""` 或 `0` 時，一邊印「冇入樣本」一邊實際收入樣本**
   - **位置**：[raw_golden.py](file:///Users/imac/wt/rx-lock/.agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/golden/raw_golden.py)（diff `_sample_results`）
   - **具體失敗情境**：
     - 若某場為 `{"racedate": "", "results": [{"horse_name": "甲 (A123)"}]}`：`not race.get("racedate")` 為 `True`（`undated += 1`，印 `冇入樣本`），但下一行 `str("") < "2026-12-16"` 係 `True`，該場照樣被寫入 `kept`（`"racedate": 0` 亦同；只有 `None` 因 `"None" > "2026-12-16"` 撞彩冇中）。
     - 非 ISO 日期字串如 `"01/01/2027"` 亦滿足 `< "2026-12-16"`，可將未來賽果漏入凍結樣本；頂層 JSON 唔係 dict 時則會拋 `AttributeError` 而非 `SystemExit`。

---

### 🟡 低嚴重度（Low）與測試缺口

- **`self_repair.py` L1287（`check_verifications`）嘅 `fresh.get("note")` 實際不可達**：唯一帶 `note` 嘅 `FAILED_STATES` 係 `tennis-wong-choi.night` 嘅 `interrupted`（`completed_at=None`），但 [self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L1235-L1236) 喺 `completed is None` 就提早 `_wait(...)`，唔會去到 L1287；亦即修正部署後若夜班被 SIGKILL，要等滿 52 小時限期過期先會結束 pending，唔會即時判驗證失敗。
- **`job_freshness.py` `tennis_night_status()` 未驗 `state` 值域**：`{"state": "", "started_at": ...}` 或未知字串／大寫 `"RUNNING"` 均通過 `isinstance(..., str)`；`""`／未知值配合退出碼 0 會報 `ok`，大寫 `"RUNNING"` 會繞過死 PID 同 4 小時逾時檢查。另 `_run_process_alive` 喺 `OverflowError` 用 `pass` 而非 `return None`，且每次呼叫都重複 `sys.path.insert(0, ...)`。
- **`wongchoi_paths.py` 與 `test_wongchoi_paths.py` 例外合約不一致**：[wongchoi_paths.py](file:///Users/imac/wt/rx-lock/wongchoi_paths.py#L457) `rel = Path(relpath)` 喺 `try` 之外，令 `{"archive_relpath": null}` 同 `{"archive_relpath": 5}` 拋裸 `TypeError` 而非 `SnapshotArchiveOffline`（repo 內多個 caller 只捉 `SnapshotArchiveOffline`）；新增測試寫 `pytest.raises((SnapshotArchiveOffline, TypeError))` 等於遷就咗呢個合約偏差。
- **`nba_bet_return_job.py` 細項**：
  - `notify_once(f'bet-return:{day}:waiting:markets', ...)` 去重 key 冇分 `now < last` 同 `now >= last`；若 21:45 前曾人手跑過一次，21:50 之後「今晚正式班已經跑晒」嗰條提示會被去重吞走。
  - `_production_run()` 對欠缺或壞掉嘅 `started_at`（或 naive 時間）冇做保護，會拋裸 `KeyError`/`ValueError`/`TypeError`（雖仍 fail closed 報紅）。
- **`docs/experiments/patches/nba_3pm_bb/evaluate.py`**：模組級 `_JSON = sqlite3.connect(':memory:', check_same_thread=False)` 冇鎖，多線程並發呼叫 `load()` 可觸發 `sqlite3.ProgrammingError`（目前單線程用風險低）。
- **測試證明唔到聲稱嘅嘢**：
  - `test_nba_bet_return_job.py` 冇測 `games_blocked:A_B:nothing_frozen`、冇測 21:45 漏跑淨返 21:00 `waiting` log、冇測 `waiting` 之後啟動崩潰經 `self_repair` 處理。
  - `test_job_freshness.py` `test_bet_return_waiting_...` 冇測 `waiting` + `exit_code=1` + 較新 stderr；`test_tennis_night_traceback_...` 反而鎖定咗 `interrupted` 嘅 `float("inf")` 寬限，冇測 `succeeded` 60 秒內啟動崩潰，亦冇測 `state=""`。
  - `test_scheduler.py` 冇測兩個夜班重疊搶鎖寫狀態檔，亦冇測 `publish_dashboard` 回傳 `cloudflare_deploy.status == "failed"` 寫 `partial`。
  - `test_raw_golden.py` 冇測 `"racedate": ""`。

---

### ❓ 未能由 code 證實
- 本機生產 Python（macOS `/usr/bin/python3` 及各 domain venv）嘅 SQLite 有冇編譯 `json_valid`（需 SQLite ≥ 3.38 / JSON1），否則 `evaluate.py` 跑真帳會即拋 `sqlite3.OperationalError`。
- 過去幾晚 `nba-wong-choi.bet-return` 真實連續失敗係咪確實源於 21:45 之後未開盤，要查本機 `nba_daily_auto/logs/run-*-pregame.json` 先確認。
- 舊賽果庫有冇合法場次缺 `results` 欄（`raw_golden.py --capture` 會因此中斷）。

FIX
