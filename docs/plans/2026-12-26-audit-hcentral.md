# 2026-12-26 發佈管理／Central 腳本審計（Gemini 只讀審計）跟進

來源：Gemini 對 `.agents/skills/central_wong_choi/scripts` 嘅只讀審計，6 項加 3 項「未確定」。
逐項讀 code 核實；有改嘅都寫咗回歸測試。測試狀態：較早一輪寫手報稱相關 3 個測試檔 53 項通過
（覆核未獨立重跑）；2026-12-27 收尾加嘅 `test_pure_renames_sort_after_modified_code_beyond_15_cap`
同對應改動喺只讀環境寫，**未行過**。入 main 前要照跑 `run_tests.sh` 同 release gate。

## 會改到評分／勝率／推介／歷史帳／發佈批准規則嘅項目（第 3 類，唔准改）

冇。六項都係排程、備份同審計佇列，唔掂評分輸入、勝率、推介、注單揀選、歷史帳或者發佈批准規則。

## 已修（第 2 類）

| # | 改咗乜 | 回歸測試 |
|---|---|---|
| 2 | `central_research_review.py`：`main()` 改用 `_exit_code()`；任何 domain `blocked`／`failed` 就 exit 1，就算其他 domain 成功都係咁。`deferred`／`preempted`／`timed_out` 照舊 exit 0（`timed_out` 可由 phase deadline 觸發），同 `_overall_status()` 嘅分類一致。receipt 內容同 `status` 欄冇改。 | `test_central_research_review.py::test_main_exit_code_fails_when_any_domain_blocked_or_failed` |
| 4 | `astra_weekly_audit.py`：`weekly_commits()` 兩條 `git log` 共用 NUL 分隔格式，改名檔只以新路徑入 `files`，避免舊路徑佔審計名額；零增刪純改名排喺實際修改之後，唔會擠走 brief 嘅 15 個名額（真實例 `7f99fa548`）。 | `test_astra_weekly_audit.py::test_renamed_code_file_is_queued_under_real_path`、`test_pure_renames_sort_after_modified_code_beyond_15_cap`（開臨時 git repo） |
| 5 | `central_daily_maintenance.py`：`run_maintenance()` 由淨係接 `DashboardBackupError` 改為接所有 `Exception`，照寫 `failed` run log 同發 ❌ 通知；非 `DashboardBackupError` 會記埋類名。`main()` 照舊 exit 1。實證：`backup_d1_ledger()` 入面 `snapshots.mkdir()`（L262）同 `partial.mkdir()`（L271）都喺 try 外面，`OSError` 會直接漏出嚟。 | `test_daily_maintenance.py::test_daily_maintenance_unexpected_exception_still_logs_and_alerts` |
| 6 | `astra_weekly_audit.py`：正式跑加非阻塞 `fcntl.flock`（`<WongChoiControl>/astra_audit/.run.lock`）；已有實例跑緊就 exit 0、唔派 Codex、唔寫 queue／latest。`--dry-run` 唔使鎖。 | `test_astra_weekly_audit.py::test_second_concurrent_run_does_not_dispatch_or_touch_queue` |

#6 補充：審計話會「靜靜覆蓋已審完或新加嘅 commit」係講大咗。兩個實例由同一個 queue 開始，
後寫嗰個會令對方審完嘅 commit 返入 pending（下週重審）；新 commit 會喺下次由舊 head 重新
extend 返出嚟，唔會永久漏。實際損失係重複 Codex 用量同當日報表被覆蓋。

## 核實咗但冇改（同原因）

### #1 同日補跑會跳過外置 WARM — 條件真，已有其他保護，唔改
- 條件成立：`collect_d1_backup_status()` 喺 WARM 未驗證時都會回 `restore_verified: True`，
  `_already_complete()` 唔睇 `warm_verified`，同日再跑會 `dormant`。
- 唔改嘅原因：WARM deferred 係設計好嘅路徑（`docs/audits/WONG_CHOI_ARTIFACT_RECOVERY_2026-10-21.md`：
  「nightly job retains … existing deferred behavior」）。deferred 嗰次已經寫 run log、發 ⚠️ 通知，
  叫用 foreground `./備份.sh` 補；`./備份.sh` 會跑 `central_wong_choi.py dashboard-backup-warm`
  （`backfill_latest_d1_warm()`），**唔再 query D1**，只補最新 snapshot 嘅 WARM。
  `collect_d1_backup_status()` 亦會持續報 `dashboard_d1_backup_warm_pending`。
- 如果照審計改：05:20 補跑（同埋 TCC 拒絕時每一晚）會重新 export D1，多出一份 snapshot、
  再 defer 一次、再發一次通知，但補唔到外置碟。
- 要量度先好決定：睇 `runs/central/<date>/durability/*.json` 入面 `status: deferred`
  有幾多晚之後冇人跑 `./備份.sh`、`warm_pending` 持續幾耐。如果經常拖，比較穩陣嘅改法係
  同日 restore 已驗證但 WARM 未驗證時，自動試 `backfill_latest_d1_warm()`（唔重新 export）。
  呢個由總指揮決定。

### #3 `central_daily_maintenance.py` 唔讀 `WC_COLD_MIRROR_ROOT` — 條件真，唔改
- 條件成立：`cold_raw = args.cold_root or DEFAULT_COLD_ROOT`，wrapper export 嘅
  `WC_COLD_MIRROR_ROOT` 冇人讀。
- 唔改嘅原因：wrapper 仲會由 `~/.wongchoi_cold_mirror_root` 讀 COLD 路徑，但 AGENTS.md
  （Google Drive 已退役，2026-11-21）寫明呢個檔已停用，2026-10-21 時佢指住 Drive archive。
  如果照審計改，部機上面淨低嘅舊檔就會令 launchd 重新寫 Drive，AGENTS.md 明文禁止
  （launchd 讀 CloudStorage 會 `PermissionError` 或者無聲卡死）。而家寫死路徑反而擋住咗呢個風險。
- 仲有嘅不一致（未改）：`storage_status.py:225` 用 env 顯示 COLD root，durability 就用
  `DEFAULT_COLD_ROOT`，兩邊可能唔同；`central_wong_choi.py dashboard-backup`／`archive-mirror`
  就用 env。呢個係「一樣嘢兩個定義」。`DEFAULT_COLD_ROOT` 同 WARM 喺同一隻外置碟，
  算唔算第二份副本都要考慮。
- 要量度：確認部機上 `~/.wongchoi_cold_mirror_root` 仲喺唔喺、指去邊；最新 durability run log
  入面 `backup.cold.destination`。總指揮定好單一 COLD 來源之後，先統一三處同埋清走 wrapper
  入面讀退役檔嘅幾行（wrapper 唔喺今次可改範圍）。

### #2 補充：全部 `timed_out` → `deferred` → exit 0，唔改
`_overall_status()` 將 `timed_out` 同 `deferred`／`preempted` 擺埋一齊；`timed_out` 可由 phase deadline 到期觸發，唔等同讓路畀 production。`--status` 驗 receipt
時，非 `succeeded` 都會變 `blocked`。如果要將連續逾時升級做失敗，要先量度
`runs/central/*/research-review/*.json` 入面成個 pass 都 `timed_out` 嘅頻率（research-review
2026-11-25 起暫停，而家冇新數據）。

### #6 補充：`write_state()` 唔係原子寫入，唔改
只會喺寫入中途 crash／碟滿時寫爛 `latest.json`；後果係 `last_audited_head()` 回 `None`，
不過只有 `queue.json` 唔存在先會用到佢（退返 7 日窗）。今次證明唔到實際會發生，冇寫測試，冇改。

### 「未確定」第 2、3 點
- `run_central_daily_maintenance.sh` 嘅 `|| true`：註解寫明係刻意唔影響 durability 退出碼，同意唔係 bug。
- `archive-mirror-backfill` `missing_ids.remove()`：`mirror_artifact()` 只會回成功狀態或者拋例外，
  拋例外時 `remove()` 唔會行到，同意唔係 bug。
