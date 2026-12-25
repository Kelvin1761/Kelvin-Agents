獨立覆核（只讀，未跑 git 或測試）發現以下問題，建議修正後再合併：

### 1. 寫手逾時防換人機制形同虛設，且測試證明唔到所聲稱行為（嚴重度：高）
- **位置**：
  - [self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_worker.py) `Worker.write_candidate()`（diff `@@ -401,24 +419,93 @@`）及 `Worker.delegate_run()`（`--timeout 1800`, `timeout=1900`）
  - [codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py#L1942-L1968)、[codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py#L2135-L2150)
  - [test_self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/tests/test_self_repair_worker.py) `test_timed_out_writer_is_never_replaced`（diff 尾段）
- **具體失敗情境**：
  - `write_candidate()` 註解寫「逾時唔換人：舊寫手嘅子程序可能仲改緊檔」，靠只 catch `(RuntimeError, OSError)`、放行 `subprocess.TimeoutExpired` 實現。
  - 但 `delegate_run()` 傳給 `codex_delegate.py` 係 `--timeout 1800`，外層 `self.command(..., timeout=1900)` 係 1900 秒。`codex_delegate.py` 內層 `subprocess.run`（Codex 1800s、Gemini 1860s）都會早過 1900s 觸發，**並由 `codex_delegate.py` 自己 catch `TimeoutExpired` 後以 exit code `1` 結束**（stderr 寫 `timeout after 1800s`）。
  - 於是 `self.command()` 永遠只會拋 `RuntimeError("command failed (1): ... timeout after 1800s ...")`，被 `write_candidate()` 接住；若該刻 `tree_state(wt) == before`（例如舊寫手嘅背景子程序仲未寫出／flush），會直接喺同一個 worktree 換下一個寫手（甚至另一家族，如 Gemini `work` → Codex `grunt`），既造成競態寫壞檔案，一旦舊寫手殘留進程之後落盤更會破跨家族隔離（`writer_families` 只記新寫手）。
  - **測試漏洞**：`test_timed_out_writer_is_never_replaced` 直接喺 fake runner `raise subprocess.TimeoutExpired`，只測咗實際幾乎唔會到達嘅 1900s 外層逾時，完全冇覆蓋真實 `codex_delegate.py` 逾時回 `rc=1` 嘅路徑。

### 2. 真實崩潰／逾時被吞成「冇額度」，拖停全日維修兼繞過中斷上限（嚴重度：高）
- **位置**：
  - [self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_worker.py) `Worker.write_candidate()`、`Worker.review()`（diff `@@ -401,24 +419,93 @@`：`if failure and not refused(failure) and self.pick_writer(families):` / `and ready:`）
  - [codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py#L1185-L1208) `note_run_health()`、`candidate_problem()`（diff `@@ -1499,7 +1499,12 @@`）
  - [test_self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/tests/test_self_repair_worker.py) `test_failed_reviewer_is_not_reported_as_missing_quota`
- **具體失敗情境（兩種）**：
  1. **連續第 2 次失敗被標 `bad`**：唯一可用嘅寫手或覆核員第 2 次崩潰／逾時（`HEALTH_FAIL_STREAK = 2`，即使逾時設 `suppress_notification=True`，`note_run_health()` 仍會喺 `model_health.json` 標 `"status": "bad"`）並退 `rc=1`。跟住 `write_candidate()` 重問 `self.pick_writer(families)` 或 `review()` 重問 `ready = self.reviewers(families)` 時，`route` 見到 `model_is_bad` 變空，令 `and self.pick_writer(families)`／`and ready` 變 False，**原本嘅 `command failed (1)` 崩潰被靜靜吞掉**，改報 `no quota for repair`／`no reviewer quota` → `run_day()` 當 `waiting_quota` 即刻停晒當日其餘單兼跳過 `rescue()`，且冇設 `interrupted=True`，唔計入 3 次中斷上限；之後每半個鐘重跑亦持續寫 `waiting_quota`（exit 0），掩蓋模型損壞。
  2. **第一個候選崩潰 (`rc=1`)、第二個候選冇額度 (`rc=3`)**：迴圈入面 `failure = exc` 用第二個 `rc=3` 覆寫咗第一個 `rc=1`，令 `not refused(failure)` 變 False，回 `(None, '')` 報 `no quota`／`no reviewer quota`（`test_failed_reviewer_is_not_reported_as_missing_quota` 亦直接斷言咗呢個行為）。第一個模型明明仲有額度，`run_day()` 卻停晒全日其餘單同 `rescue()`；而且因為 `reason` 係 `no quota...` 而唔係 `interrupted=True`，若該單令第一個模型確定性崩潰而後備無額度，會繞過 `interruptions() < 2` 上限每日無限重試。

### 3. 強制跨家族後 `agy` 變必備工具，但 `tool_env()` 冇檢查，缺 CLI 會無聲偽裝成 `waiting_quota`（嚴重度：中高）
- **位置**：
  - [self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_worker.py#L365-L376) `tool_env()`、`process()`（diff `@@ -593,7 +680,7 @@`）、`main()`（diff `@@ -1131,12 +1208,16 @@`）
- **具體失敗情境**：
  - 以前 Codex 可獨立完成寫＋審，所以 `tool_env()` 只檢查 `('codex', 'git', 'node')` 合理；而家任何單都必須 Codex＋Gemini 跨家族，冇 `agy` 永遠唔會開到工。
  - 若 launchd 環境缺 `agy`（或 `agy` 唔喺 PATH），`tool_env()` 仍回 `[]`；`route` 因 `agy 唔喺 PATH` 唔列 Gemini 角色；`pick_writer()` 永遠回 `None` → `process()` 回 `status: 'no_quota'` → `main()` 寫 `worker-latest.json` 為 `status: 'waiting_quota'` 且 **exit 0**，監控完全收唔到工具失蹤告警。
  - 同一處 `process()` 將 `pick_writer()` 拋出嘅任何 `RuntimeError`/`OSError`（例如 `codex_delegate.py` 壞咗或 `route output invalid`）亦吞成 `status: 'no_quota'`，令 `main()` 一樣寫 `waiting_quota`（exit 0）。

### 4. `worker-latest.json` 新狀態 `waiting_quota` 同 `job_freshness.py` / `self_repair.py` 原有合約未對齊（嚴重度：中）
- **位置**：
  - [self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_worker.py) `main()`（diff `@@ -1131,12 +1208,16 @@`）
  - [job_freshness.py](file:///Users/imac/wt/rx-lock/.agents/scripts/job_freshness.py#L134)、[job_freshness.py](file:///Users/imac/wt/rx-lock/.agents/scripts/job_freshness.py#L156-L157)、[job_freshness.py](file:///Users/imac/wt/rx-lock/.agents/scripts/job_freshness.py#L1109)
  - [self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L73-L74)、[self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L579)、[self_repair.py](file:///Users/imac/wt/rx-lock/.agents/scripts/self_repair.py#L1234-L1256)
- **具體失敗情境**：
  - `central-wong-choi.self-repair-worker` 已登記監察 `worker-latest.json`，但 `"waiting_quota"` 唔喺 `job_freshness.COMPLETED_HEALTHY_STATES`，亦唔喺 `self_repair.VERIFY_OK_STATES`／`VERIFY_WAIT_STATES`。
  - 正常 exit 0 冇舊警報時 `job_freshness.classify` 仍回 `ok`；但一旦該 job 曾失敗開咗警報，之後恢復正常（exit 0）卻進入 `waiting_quota`，`self_repair._success_after_alert()` 永遠唔會解除舊警報；若進入 `check_verifications()` 亦唔會認做合法等待狀態，到期會誤升級 `verify_failed`；而若 launchd 殘留非 0 exit code，`job_freshness.classify` 亦無法憑 `waiting_quota` 判自癒而持續報 `warn`。

### 5. `codex_delegate.py` `--no-fallback` 對 Neon 即場 429 違反退出碼 3 合約，測試用假值遮住咗（嚴重度：中）
- **位置**：
  - [codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py#L1981-L2016)、[codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py#L2066-L2090)（diff `@@ -2076,7 +2087,8 @@`、`@@ -2317,6 +2331,8 @@`）
  - [test_codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/tests/test_codex_delegate.py) `test_no_fallback_never_switches_company`
- **具體失敗情境**：
  - `--no-fallback` 說明「用唔到就退出碼 3」，`self_repair_worker.refused()` 亦靠 exit code `3` 識別額度拒絕。
  - 但 `role='b_review'`（Neon）開工時未暫停、跑到一半撞 429 時，`cmd_run_gemini()` 設 `args._quota_tier = 'neon'` 並回 **`1`**；`_cmd_run()` L2073 因 `args._quota_tier != 'hydrogen'` 直接回 **`1`** 而非 `3`（如果咁啱寫 quota 檔 `OSError`，`Worker.review()` 就會因 `rc=1` 且 `ready` 仍有 `b_review` 而誤判為崩潰）。
  - **測試漏洞**：`test_no_fallback_never_switches_company` 對 `b_review`（`down=False`）嘅 fake `run_gemini` 硬設 `args._quota_tier = 'hydrogen'` 同 `return 3`，同真實 `cmd_run_gemini`（設 `'neon'`、即場 429 回 `1`）完全唔同，冇測到真實路徑。

### 6. `independent()` 對異常型別／未知家族 fail-open（嚴重度：低至中）
- **位置**：
  - [self_repair_worker.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_worker.py) `independent()`（diff `@@ -380,6 +380,24 @@`）
  - [self_repair_saver.py](file:///Users/imac/wt/rx-lock/.agents/skills/shared_wong_choi/self_repair_saver.py) `run()`（diff `@@ -97,6 +97,8 @@`）
- **具體失敗情境**：
  - `return bool(families) and REVIEWERS.get(record.get('reviewer')) not in (None, *families)` 冇驗 `families` 係 list 且元素全部屬於 `WRITERS.values()`。若 JSON 破損或誤寫成字串 `'gemini'`，`*families` 會解包成單字元 `('g','e','m','i','n','i')`，`independent({'writer_families': 'gemini', 'reviewer': 'b_review'})` 會回 **`True`**（同家族放行）；若含未知字串如 `['unknown']` 亦對所有覆核員 fail-open。建議強制 `isinstance(families, list) and bool(families) and set(families) <= set(WRITERS.values())`，並交叉核對 `writer`（若有）所屬家族在內。

### 7. 其他次要觀察
- **時間注入不一致（低）**：[codex_delegate.py](file:///Users/imac/wt/rx-lock/.agents/scripts/codex_delegate.py) `route(..., now=now)` 冇將 `now` 傳給 `candidate_problem()`，新增嘅 `gemini_paused_until(tier=tier.group(2))` 直接用系統 `time.time()`，同 `_pace_sort` 用 `now` 唔一致（亦令冇隔離 `control_root()` 嘅 `SurplusTest.r()` 喺系統時間過咗其寫死嘅 `NOW=1_800_000_000` 後可能受本機 quota 檔影響）。
- **重試寫手覆寫 artifact（低）**：`Worker.repair()` 傳 `artifacts / f'writer-{attempt}'` 畀 `write_candidate()`，寫手換人重試會覆寫第一個失敗寫手嘅 `.output.txt`/`.prompt.txt`（覆核嗰邊已用 `ROLE-{attempt}` 分開）。
- **未能由 code 證實嘅事項**：`GEMINI_DIFF_LIMIT = 60_000` 字（純中文可達 ~180KB）超過 `agy` 單次讀檔 46,080 bytes／800 行截斷，且 `codex_delegate.py` 前言同時寫咗 `hydrogen_ro.py` 可行指令＋限 300 字，同 `review()` 嘅 `You cannot run commands` 有輕微矛盾；真 Neon 喺大 diff 下會否穩定續讀並抄返 `DIFF_END` 暗號未能由 code 證實，須按計劃文件於本機實測。

FIX
