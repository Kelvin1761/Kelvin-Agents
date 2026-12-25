只讀覆核完成（冇改檔、冇跑 git 或測試）。

### 發現問題

#### 1. 【中】Gemini `-high`／`neon-xhigh` 模型被標 `bad` 後無法靠每朝探測恢復，令 `self-repair-worker` 永久報 `error`／`failed`
- **位置**：[codex_delegate.py]（`PROBES`）、[codex_delegate.py]（`cmd_health`）、[codex_delegate.py]（`_probe_once`）、[codex_delegate.py]（`cmd_run_gemini` 429 仍計入 `note_run_health`）、[self_repair_worker.py]（`process`）；以及 [2026-12-25-srbackup-fixes.md] 嘅假設。
- **具體失敗情境**：
  1. `self_repair_worker` 嘅 `work` 用 `gemini-helium-high`／`gemini-4-hydrogen-high`，`b_review` 用 `gemini-4-neon-xhigh`；同 Codex 唔同，Gemini slug 帶 effort 後綴。
  2. `cmd_run_gemini` 遇 429（或任何暫時性出錯）都會寫 `ok=False, caller_fault=False` 並叫 `note_run_health(model, ...)`。只要 `gemini-4-neon-xhigh`（或 `gemini-helium-high`＋`gemini-4-hydrogen-high`）連續兩次 429（隔住冷卻窗、中間冇成功）或者連續兩次短暫崩潰，就會按完整 slug 喺 `model_health.json` 標做 `"bad"`。
  3. 額度冷卻完之後，`route()` 會跳過標咗 `"bad"` 嘅模型並放入 `unhealthy`，所以 `self_repair_worker` 永遠唔會再派佢；但每朝 `codex_delegate.py health --probe` 嘅 `PROBES` **冇 Neon**，而且 Helium／Hydrogen 只探測 `--effort low`（`gemini-helium-low`、`gemini-4-hydrogen-low`），`cmd_health` 亦只按 `r['slug']` 精確鍵恢復。
  4. 結果：`gemini-4-neon-xhigh`、`gemini-helium-high`、`gemini-4-hydrogen-high` 一旦標壞就**永遠唔會自動清走**（與 [2026-12-25-srbackup-fixes.md]「額度返嚟之後到每朝探測之前會報 `error`」矛盾；嗰句只對唔帶 effort 後綴嘅 Codex 模型成立）。一旦剩低模型夾唔到跨家族（例如 Astra／Sol 週預算滿，或者 Gemini 兩邊都標壞），`pick_writer()` 回 `None` 而 `pick_writer(sick=True)` 有結果，`self-repair-worker` 會每 30 分鐘永久報 `status='error'`／`worker-latest.json` `failed`（exit 1），直至人手干預。
- **建議方向**：429 額度暫停唔應計入 `note_run_health`（或者 `PROBES` 補 Neon 同 `cmd_health` 探測某 Gemini tier 成功時一併恢復同 tier 嘅其他 effort slug）。

#### 2. 【低】`run_day()` 遇單一家族配對冇額度即 `break`，會提早停低原本可用另一家族配對嘅剩餘單
- **位置**：[self_repair_worker.py]、[self_repair_worker.py]、[self_repair_worker.py]。
- **具體失敗情境**：例如 Codex 有餘額排先，單 A 用 `grunt` 寫完後 `b_review`（Neon）撞 429（只暫停 `neon`，`helium`/`hydrogen`＋Codex Astra 仍然可用），或者單 A 第一輪 Gemini 寫完、第二輪鎖死 `families={'gemini'}` 而 Astra／Sol 啱啱用爆（Terra＋Neon 仍然可用）。單 A 回 `no reviewer quota`／`no quota for repair` 後，`run_day()` 見 `waiting_quota(outcome)` 為真就即刻 `break` 兼跳過 `rescue()`，並寫 `dormant`；同隊其餘單 B 要延遲 30 分鐘到下一轉（單 A 變 `retry_tomorrow`）先會跑。另外，若 `repair()` 途中另一排程將同組剩餘模型標做 `bad`，`write_candidate`/`review` 冇跑過而回 `(None, '')`，仍會報 `no quota`（計 `retryable`）而唔係 `error`。

#### 3. 【低】`cmd_run_gemini` 逾時偵測依賴牆鐘同 `error` 非空，且逾時帶 429 仍會重試 Hydrogen
- **位置**：[codex_delegate.py]、[codex_delegate.py]。
- **具體失敗情境**：
  - `time.time() - started >= args.timeout` 用牆鐘而非 `time.monotonic()`；若 NTP 回調或 `agy --print-timeout` 提早少於一秒收工，或若 `agy --print-timeout` 回 `status="SUCCESS"` 夾空 `response`（`error is None`），就唔會設 `_timed_out=True`，退出碼會係 1 而非 124，令 `write_candidate()` 喺樹未見改動時換寫手。**（未能由 code 證實 `agy --print-timeout` 嘅實際輸出格式。）**
  - 若 `helium` 耗盡 `args.timeout` 同時回 429（設咗 `_timed_out=True` 又設咗 `_quota_tier="helium"`），`_cmd_run` L2088 未檢查 `_timed_out` 會再起一次 `hydrogen`（對 `self_repair_worker` 會被外層 `timeout=1900` 殺停，但對直叫 `codex_delegate` 會多等一輪 timeout）。

#### 4. 【低】Helium＋Hydrogen 429 會連帶封鎖 Neon（不對稱），令一個單元測試走咗真實 `codex_delegate` 唔會行嘅路徑
- **位置**：[codex_delegate.py]（`gemini_paused_until`）、[codex_delegate.py]（`gemini_unavailable`）、[test_self_repair_worker.py]。
- **具體失敗情境**：Neon 429 只暫停 `neon`（唔影響 Helium／Hydrogen），但 Helium 同 Hydrogen 都 429 時 `gemini_paused_until(tier=None)` 會回非空，令 `gemini_unavailable()` 連 `b_review`（Neon）都一齊封。`test_next_writer_takes_over_only_from_an_untouched_tree` 用 `Routes` mock 測 `work` 回 `(3, '429', False)` 改由 `grunt`＋`b_review` 完成，實際 `codex_delegate` 遇雙 429 唔會開到 `b_review`（只喺 `work` 崩潰、單 tier 冇 catalog、或 `grunt` 超預算等情況先會換對）。**（未能由 code 證實 Google 側 Neon 同 Helium／Hydrogen 係咪共用額度。）**

#### 5. 【低】兩個細微邊界位
- [codex_delegate.py]：`if fallback is None and getattr(args, "_quota_tier", None): return result` 喺 `no_fallback` 檢查之前；對冇 `GEMINI_FALLBACK_ROLE` 嘅角色（如 `third`），加 `--no-fallback` 中途 429 會回 1 而唔係 3（目前 `self_repair_worker` 只用 `work`/`b_review`，唔受影響）。
- [self_repair_worker.py]：`independent(record)` 未先驗 `isinstance(reviewer, str)`，若損壞 JSON 嘅 `reviewer` 係 list/dict 會拋 `TypeError` 而唔係回 `False`（喺 [self_repair_saver.py] 內會被 `except Exception` 捉住轉 `needs_opus`，仍屬 fail-closed）。

---

### 重點核對清單

- **逾時（124）**：Codex／Gemini 逾時退出碼 124、`command()` 轉 `TimeoutExpired`、`write_candidate()` 唔換寫手、全部叫方（`review_ai`、`review_investigator`、`health_sweep`、`learning_signoff`、`self_repair_triage`、`astra_weekly_audit`、`_probe_once`）只分 `0`/非`0` 同 `3` —— 核實成立（除上述低嚴重度第 3 項邊界）。
- **崩潰 vs 冇額度**：`write_candidate()`／`review()` 記住首個真崩潰、唔再將崩潰當冇額度、唔停當日其他單、計入中斷上限、寫手檔名唔再互冚 —— 核實成立；但 Gemini `-high`/`neon-xhigh` 標 `bad` 後無法靠探測恢復（見第 1 項【中】）。
- **缺 `agy` 同壞 `route`**：`main()` 先跑 `tool_env(('agy',))` 攔截；`process()` 派工表異常報 `error`；`run_day()` `error` 唔寫 notice `.done` —— 核實成立。
- **狀態登記（`dormant`＋`waiting_quota`）**：[job_freshness.py]（`COMPLETED_HEALTHY_STATES` 含 `dormant`）同 [self_repair.py]（`VERIFY_WAIT_STATES` 含 `dormant`、唔喺 `VERIFY_OK_STATES`，唔會誤解舊警報或誤判驗證）兩邊一致 —— 核實成立。
- **Neon 429 退出碼**：`work` 同 `b_review` 加 `--no-fallback` 開工前／中途 429 都回 3 且唔轉 Codex，測試行真 `cmd_run_gemini` 同真子程序 —— 核實成立（第 1、4、5 項細位見上）。
- **`independent()` 失敗時收緊**：限定 `list`＋全部係已知家族＋覆核員屬另一家族；[self_repair_saver.py] 喺 Opus 審核同 `./保存.sh` 前攔截並 `escalate` 去 `needs_opus`（包括冇記家族嘅舊候選）—— 核實成立。
- **上一輪 7 項**：預檢覆核額度、跨家族三道防線、拆走 Sonnet、修正 `waiting_quota` 誤判、第二輪用 `tree_state()` 容許換手、`main()` 補回 `notice_intake` import、補齊關鍵路徑測試 —— 全部已修好（除第 1 項模型健康恢復死鎖同未能喺只讀／雲端驗證嘅真 `agy` 大 diff／`--print-timeout` 行為）。

FIX
