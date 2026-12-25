獨立覆核完成（只讀，未改動任何檔案、未執行 git 或測試）。以下問題按嚴重度排列（行號以套用 diff 後嘅新檔位置計）：

### 發現問題

1. **【高｜競態＋檔案寫壞】澳洲 wrapper 拆兩次攞鎖、`--should-defer` 喺鎖外跑**
   - **檔案／位置**：[run_au_daily_schedule.sh](file:///Users/imac/wt/rx-lock/.agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh) L91-108、[wongchoi_self_update.py](file:///Users/imac/wt/rx-lock/.agents/scripts/wongchoi_self_update.py) L115-147（`_deferred_since`）、L287-290（`main`）
   - **具體失敗情境**：
     - **中途換碼競態**：AU 先 `--locked git fetch` 再**即刻放鎖**，喺無鎖下做 `git rev-list` 同 `--should-defer`。如果放鎖後另一 wrapper（如 HKJC）攞鎖開始 `git merge --ff-only` 改寫 `.py` 檔，而 AU 同時喺 `--should-defer` 見到剛啟動嘅 NBA 而回 `0`（跳過 merge），AU 唔會再攞 `_update_lock` 就直接 `exec control_plane.py`，正正撞中「換緊 code 時半舊半新開工」。
     - **stamp 並發寫壞／復活**：`--should-defer` 喺鎖外用非原子 `stamp.write_text(...)`（先 truncate 成 0 byte）寫兩份延後檔，會同揸住 `_update_lock` 嘅其他 wrapper 撞車：對方可能讀到半寫空檔；或者 AU 見到某班跑緊準備寫舊版 `V1 T0`，期間嗰班收工、另一 wrapper 已 `_forget_deferral` 兼升上 `V2`，AU 先補寫 `V1 T0` 令舊起點復活，日後回滾 `V1` 即刻誤當等夠 12 個鐘強追。
     - **斷網雙重逾時**：前手 wrapper 斷網 `git fetch` 卡滿 120s 放鎖後，AU 嘅 `--locked git fetch` 唔會跳過 fetch，反而再卡多 120s（總計 240s），令同秒開工嘅第三個 wrapper（`UPDATE_WAIT_SECONDS=150`）等唔切逾時。
   - **建議**：AU 做完 `MAPPING` 檢查後，成段 `fetch → rev-list → should_defer → merge` 應收歸 `wongchoi_self_update.py` 單次揸鎖內原子完成，而唔係由 shell 拆散三段呼叫。

2. **【高｜錯誤邏輯＋測試證明唔到聲稱】12 小時強追同 AU 追上之後冇清延後記錄（第 3 項修補漏位）**
   - **檔案／位置**：[wongchoi_self_update.py](file:///Users/imac/wt/rx-lock/.agents/scripts/wongchoi_self_update.py) L167-185（`should_defer`）、L256-281（`_fast_forward`）、[run_au_daily_schedule.sh](file:///Users/imac/wt/rx-lock/.agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh) L100-108、[test_scheduler_self_update.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/tests/test_scheduler_self_update.py) L460-476
   - **具體失敗情境**：
     - 喺 `_fast_forward`：當 `waited >= MAX_DEFER_SECONDS`（或 `busy_domains()` 拋錯），`should_defer` 回 `False` 但**冇呼叫 `_forget_deferral(root)`**；之後 `git merge --ff-only` 成功升上 `V2`（L271）亦**冇清 stamp**。如果 `V2` 喺未有其他非 AU wrapper 跑 `behind == 0` 之前退返 `V1`，舊 `V1 <12h 前>` stamp 仲喺度，下次一撞到有班跑緊就會即刻強行中途換碼。
     - 喺 `run_au_daily_schedule.sh`：`BEHIND -eq 0` 只行 `:`，而且 `--locked git merge --ff-only` 成功後同樣冇清 stamp。由發佈 `_sync_checkout` 或 AU 自己追上 `V2` 後，舊 stamp 一樣唔會清。
   - **測試缺口**：`test_a_rolled_back_version_does_not_reuse_an_old_wait` 升級前手動 `LOCK_UN` 放咗香港鎖，只測到 `if not busy: _forget_deferral` 嗰條路，證明唔到「12 小時強追後回滾」同「AU 追上後回滾」。

3. **【中高｜錯誤邏輯】用 `waited < LOCK_POLL_SECONDS` 推斷「有冇等過鎖＋人哋啱啱 fetch 完」唔可靠**
   - **檔案／位置**：[wongchoi_self_update.py](file:///Users/imac/wt/rx-lock/.agents/scripts/wongchoi_self_update.py) L191-203（`_update_lock`）、L232（`self_update`）
   - **具體失敗情境**：
     - `_update_lock` 喺 `(root / LOCK_NAME).open("w")` **之前**就計 `started = time.monotonic()`。Mac 剛瞓醒或磁碟忙時，就算完全冇競爭（第一次 `flock` 即中），只要 `open("w")` 加 `flock` 慢過 0.5 秒，`waited < LOCK_POLL_SECONDS` 變 `False`，唯一開工嘅 wrapper 會**靜靜跳過 `git fetch`** 兼冇任何警告。
     - 如果前手揸鎖者 `git fetch` 失敗／中途被 `SIGKILL` 殺死，或者係 AU 嘅 `--locked git merge`，後到等過鎖嘅 wrapper 一律 `fetch=False`，既唔補 fetch 亦唔出警告。
   - **建議**：至少明確回傳布林 `did_wait`，並只喺確認最近一次 `fetch` 成功先跳過（例如成功 fetch 後喺鎖內記低時間戳）。

4. **【中高｜錯誤被吞＋同原有合約不符】`run_locked`／`--should-defer` 無異常保護，AU `2>/dev/null` 吞警告兼誤報原因**
   - **檔案／位置**：[wongchoi_self_update.py](file:///Users/imac/wt/rx-lock/.agents/scripts/wongchoi_self_update.py) L206-214（`run_locked`）、L285-296（`main`）、[run_au_daily_schedule.sh](file:///Users/imac/wt/rx-lock/.agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh) L92、L105-108
   - **具體失敗情境**：
     - `main()` 將 `--should-defer` 同 `--locked` 放喺 `try/except Exception` 之前，`run_locked()` 亦冇攔 `OSError`（鎖檔開唔到、指令唔存在）同 `subprocess.TimeoutExpired`（逾時 120s），出事直接爆未捕獲 traceback，違背模組「失敗只 warn、唔爆錯」合約；而且 `--locked` 用 `MERGE_TIMEOUT` 行 `git fetch`（現時剛好都係 120s，但耦合錯常數）。
     - `run_au_daily_schedule.sh` 兩句 `--locked` 都有 `2>/dev/null`，吞晒 `wongchoi_self_update.py` 印去 stderr 嘅逾時警告同 traceback；加上鎖逾時同 git 失敗同樣回 `1`，AU 會將「等鎖超過 150 秒」誤報成「`git fetch 失敗`」或「`fast-forward 失敗（工作區可能有其他改動）`」並傳落 `WC_AU_CODE_UPDATE_WARNING`。
     - 若 `--should-defer` 因 `Path(args[1]).resolve()` 出 `OSError` 或參數異常而 crash（exit 1），AU `elif` 會當成「唔使等」照做 `git merge`。

5. **【中｜錯誤邏輯】`_stamps()` 同 `_deferred_since()` 冇檢查 `_git()` 退出碼，會寫壞 stamp 甚至永久延後**
   - **檔案／位置**：[wongchoi_self_update.py](file:///Users/imac/wt/rx-lock/.agents/scripts/wongchoi_self_update.py) L106（`_stamps`）、L117（`_deferred_since`）
   - **具體失敗情境**：
     - `_git()` 設 `check=False`。一旦 `git rev-parse HEAD` 失敗（`returncode != 0`, `stdout == ""`），`head` 變 `""`，舊 stamp 全部唔中 `version == head`，`start` 重設為 `now`，之後 `stamp.write_text(f"{head} {start}\n")` 將兩份 stamp **覆寫成只得 1 個 token 嘅 `" <now>\n"`**。下次恢復正常時 `.split()` 解包報 `ValueError` 重置 12 小時計時；若持續失敗則每次 `waited ≈ 0`，永久延後、打破 12 小時上限。
     - `git rev-parse --git-path ...` 失敗（`stdout == ""`）時，`root / ""` 會靜靜變成 `root`（repo 目錄本身），令讀寫／`unlink` 打落 repo 根目錄並出誤導警告。

6. **【中｜同原有合約不符】`release_automation._data_root()` 讀標記檔冇攔 `OSError`，唔會退返總資料根兼可令自動發佈 merge 後卡死**
   - **檔案／位置**：[release_automation.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/release_automation.py) L160-169（`_data_root`）、L194（`_wait_for_schedules`）、L333（`auto_approve_release`）
   - **具體失敗情境**：
     - 同 `wongchoi_paths._resolve_root()`（[wongchoi_paths.py](file:///Users/imac/wt/rx-lock/wongchoi_paths.py#L165-L177) 有 `try/except OSError`）唔同，`_data_root()` 直接呼叫 `marker.is_file()`／`marker.read_text()`。若 `.wongchoi_au_data_root` 或 `.wongchoi_hk_data_root` 權限／I/O 異常，會直接拋 `OSError` 而唔會 fallback 去 `WONGCHOI_DATA_ROOT`／`.wongchoi_data_root`。
     - 喺 `busy_domains()` 會被當成該旺財冇跑（漏保）；喺 `auto_approve_release()` 因為 `_wait_for_schedules()` 喺 `approve_release()` **merge 去 `main` 之後**先跑，呢個 `OSError` 會令發佈跳入 `blocked`（已 merge 但未 activate）。

7. **【中｜測試證明唔到聲稱】`test_checking_never_takes_the_schedule_lock` 冇守住「無鎖探測」同跨程序情境**
   - **檔案／位置**：[test_scheduler_self_update.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/tests/test_scheduler_self_update.py) L336-358、[test_release_automation.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/tests/test_release_automation.py) L240-250
   - **具體問題**：
     - 改用 `F_GETLK` 真正要防嘅係把鎖**無人揸住**時短暫 `flock` 撞死剛開工嘅排程；但測試只喺**揸住鎖**嘅 `for` 迴圈入面 patch `fcntl.flock` 為 `pytest.fail`，L346 同 L354 兩次**無鎖探測完全冇開呢個 guard**。
     - 測試全程喺同一 process 內揸鎖，冇開獨立子程序驗證跨程序 `F_GETLK` 偵測 `flock`；另 `lock.chmod(0)` 冇放喺 `finally` 還原權限（root 下亦測唔到）。
     - `test_locked_command_shares_the_update_lock` 只靠字串檢查 AU script 有 `--locked`，證明唔到 `fetch`／`--should-defer`／`merge` 之間無競態，亦冇測 `run_locked` 逾時或開鎖失敗。

### 檢查過冇發現問題
- **鎖漏放**：`_update_lock()` 同 `_lock_is_held()`（Linux 分支）都包喺 `with ... open(...)` 同 `finally: flock(..., LOCK_UN)` 內，正常或拋錯都會放鎖及關 fd。
- **鎖路徑對齊**：`DOMAINS` 11 個項目經對照 `hkjc_daily_schedule.py`、`hkjc_live_results.py`、`au_daily_schedule.py`、`nba_daily_schedule.py`、`nba_bet_return_job.py` 及 `tennis_*.py` 原碼，檔名與路徑邏輯一致。
- **Python 3.9 語法／Shell 變數引號**：改動檔皆有 `from __future__ import annotations`，未見 3.10+ 執行期語法；`run_au_daily_schedule.sh` 新增行冇違反 `$VAR` 緊接非 ASCII 規則。

### 未能由 code 證實（總指揮上線前需本機核實）
- **macOS `F_GETLK` 實測**：雲端只跑過 Linux 分支，未跑過 `sys.platform == "darwin"` 嘅 `struct.pack("qqihh", 0, 0, 0, fcntl.F_WRLCK, 0)`＋`O_RDONLY` `F_GETLK`（雖然對齊同 XNU `struct flock`／`v_lockf` 設計相符，仍必須喺真 Mac 補齊跨程序＋無鎖 guard 測試實跑驗證）。
- **生產 worktree 嘅 `.wongchoi_*root` 標記檔**：HKJC／NBA／Tennis／中央各 wrapper 唔會 export `WONGCHOI_AU_DATA_ROOT`／`WONGCHOI_HK_DATA_ROOT`／`WONGCHOI_DATA_ROOT`；本機需確認生產 worktree 確實存在 `.wongchoi_data_root`（或平台標記檔），否則非 AU wrapper 會全部搵唔到 `au` 同 `hkjc_live` 把鎖。

FIX
