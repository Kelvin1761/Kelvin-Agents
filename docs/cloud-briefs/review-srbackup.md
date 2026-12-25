### 覆核範圍同方法說明
- **只讀審查，冇改動任何檔案**。由於唯讀環境封鎖 `git` 同 `pytest`，今次**冇跑 `git diff` 或任何測試**，係直接靜態核對 worktree 內相關檔案：[self_repair_worker.py](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py)、[notice_intake.py](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/notice_intake.py)、[test_self_repair_worker.py](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/tests/test_self_repair_worker.py)，並對照 [codex_delegate.py](file:///Users/imac/wt/wc-srbackup/.agents/scripts/codex_delegate.py)、[self_repair_saver.py](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_saver.py)、[job_freshness.py](file:///Users/imac/wt/wc-srbackup/.agents/scripts/job_freshness.py)、[review_ai.py](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/review_ai.py) 同 [install_self_repair_v2.sh](file:///Users/imac/wt/wc-srbackup/.agents/skills/central_wong_choi/install_self_repair_v2.sh)。
- **已核實冇放寬嘅部分**：入分白名單／黑名單（`allowed_path`、`direct_scoring_dependencies`、`golden_scoring.py`）、紅綠 regression 測試、`CONTENT_RULES: OK`、saver 兩層審核同 `worker.lock` 下先落盤 `sonnet: True` 再開工（進程喺 `sonnet_run` 中途被殺仍會鎖住當日 Sonnet 名額，且 `retry_tomorrow` 擋住同日重試）都保留完整。`worker-latest.json` 寫 `waiting_quota` 喺 [job_freshness.py](file:///Users/imac/wt/wc-srbackup/.agents/scripts/job_freshness.py#L155-L157) 唔屬 `FAILED_STATES`，退出碼 0 時唔會誤報紅燈。

---

### 發現嘅問題

#### 1. `pick_writer` 冇為 `work`／`grunt`／`chore` 預檢覆核額度，令「Codex 冇額度＋Gemini 有額度」時 Sonnet＋Neon 幾乎死鎖
- **檔案:行**：[self_repair_worker.py:422-429](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L422-L429)、[self_repair_worker.py:811-813](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L811-L813)
- **具體情境**：Codex 停派（或 Astra＋Sol 都超每週預算），但 Gemini 可用。`codex_delegate.py route heavy` 先返回 `('work', 'gemini')`；`pick_writer()` 直接返回 `'work'`（只有 `sonnet_free()` 有預檢 `quota('review', ...)`）。同理，Gemini 停派而 Astra＋Sol 超預算時，`grunt`／`chore` 亦會喺冇覆核員情況下開工。
- **會出咩錯結果**：先喺 `worker-state.json` 扣 1 個每日名額、開 worktree、空跑最多 30 分鐘 Gemini `work` 改檔，到第 811 行 `quota('review', 'work')` 先因為 Neon 同家族被拒而落入 `needs_opus (no reviewer quota)`、留低 dirty worktree、觸發 `run_day()` `break` 停晒當日其餘事故並報 `waiting_quota`。明明「Sonnet 寫＋Neon 審」可用兼跨家族，卻永遠輪唔到。
- **嚴重程度**：**高（High）**

#### 2. 跨家族覆核規則有三處破口（`delegate_run` 靜默退回、同家族 Codex 覆核、兩輪換寫手）
- **檔案:行**：[self_repair_worker.py:404-420](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L404-L420)、[self_repair_worker.py:487-488](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L487-L488)、[self_repair_worker.py:782-811](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L782-L811)（對照 [codex_delegate.py:106-111](file:///Users/imac/wt/wc-srbackup/.agents/scripts/codex_delegate.py#L106-L111)、[codex_delegate.py:1609-1616](file:///Users/imac/wt/wc-srbackup/.agents/scripts/codex_delegate.py#L1609-L1616)、[codex_delegate.py:2061-2079](file:///Users/imac/wt/wc-srbackup/.agents/scripts/codex_delegate.py#L2061-L2079)）
- **具體情境**：
  1. `delegate_run` 只對 `chore` 加 `--provider codex`，冇對 `b_review` 加 `--provider gemini`（對比 [review_ai.py:498](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/review_ai.py#L498)）。若 `route('review')` 揀咗 `b_review` 後 Gemini 變不可用，`codex_delegate.py` 會靜靜退返 Codex `review`（Astra）；而 `work` 若 Helium＋Hydrogen 同撞 429，亦會靜靜退返 Codex `grunt`（Terra）並回傳 rc=0，但 worker 仍以為 `writer='work'`。
  2. `quota('review', writer)` 冇向 `codex_delegate.py route review` 傳 `--writer`，且 `allowed` 對 Codex 寫手（`grunt` 同新加嘅 `chore` Luna）依然放行同屬 OpenAI/Codex 家族嘅 `review`／`review_sol`，連 Neon 可用都唔會避開同家族。
  3. 兩輪修復中 `result['writer']` 同 `quota('review', writer)` 只睇**最新一輪**寫手。若第 1 輪用 Gemini `work` 改檔、覆核回 `FIX`（同時用完 Astra/Sol 預算），第 2 輪換成 `grunt`/`chore`/`sonnet` 喺同一個 worktree 微調，第 2 輪就會放行 Neon (`b_review`) 去審同 SHIP 主要由 Gemini 寫嘅累積 diff。
- **會出咩錯結果**：寫手同第一線覆核員落入同一家族（Codex 審 Codex、或 Neon 審 Gemini 第 1 輪改動），違反跨家族規則，且 `result['writer']` 記錄失真。
- **嚴重程度**：**高（High）**

#### 3. `sonnet_run` 缺少檔案邊界隔離、載入 user settings、用 argv 傳大 prompt 且冇設 `stdin=DEVNULL`／`USER`
- **檔案:行**：[self_repair_worker.py:362-363](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L362-L363)、[self_repair_worker.py:381-390](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L381-L390)、[self_repair_worker.py:462-479](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L462-L479)
- **具體情境**：
  1. `sonnet_run` 處理不可信診斷包／通知文字，直接跑 `claude -p prompt --permission-mode acceptEdits --setting-sources user --tools Read Grep Glob Edit Write`（冇 OS sandbox、冇 `--disable-slash-commands`）。唔同 Codex Seatbelt（鎖死 worktree 兼 `.git` 唯讀）或 Gemini `hydrogen_ro`（路徑白名單＋`--no-agy-refs`）。
  2. `install_self_repair_v2.sh` 冇設 `USER`，`tool_env()` 亦冇補 `USER`（[codex_delegate.py:1287](file:///Users/imac/wt/wc-srbackup/.agents/scripts/codex_delegate.py#L1287) 已記錄 launchd 冇 `USER` 會讀唔到 macOS 鑰匙圈而誤報登出）。
  3. 完整 `prompt`（rescue 可疊加最多 ~24KB `prior`，第 2 輪再疊覆核意見）放喺 argv 而非 stdin；且 `invoke()` 冇設 `stdin=subprocess.DEVNULL`；轉跑 Sonnet 前亦冇 `unlink` `artifact.with_suffix('.output.txt')`（會殘留 Luna 舊失敗輸出）。
- **會出咩錯結果**：
  1. 若遇 prompt injection，`Read`/`Grep`/`Glob` 可讀本機任意檔案（holdout、私鑰、`~/.wongchoi_offsite.key` 等）並夾入 diff／reply 外流；`--setting-sources user` 會載入 `~/.claude/settings.json` 嘅 hooks／權限規則，若當中准許寫 worktree 外路徑，改動完全繞過 `changes(wt, base)`；linked worktree 嘅 `wt/.git` 檔亦冇唯讀保護。
  2. launchd 下 `claude -p` 可能因缺 `USER` 失敗；大 prompt 撞 `ARG_MAX` 時拋出嘅 `OSError` 唔以 `command failed` 開頭（[681 行](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L681)），會直接永久失敗（唔設 `interrupted=True`）卻已扣走今日 Sonnet 名額；非 devnull stdin 下有掛等風險。
- **嚴重程度**：**高（High）**（安全邊界放寬＋launchd 可靠性）

#### 4. `waiting_quota` 有誤判同漏判，且 `run_day()` 喺 `break` 後仍照跑 `rescue()`
- **檔案:行**：[notice_intake.py:127-129](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/notice_intake.py#L127-L129)、[self_repair_worker.py:680-683](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L680-L683)、[self_repair_worker.py:819-822](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L819-L822)、[self_repair_worker.py:1045-1052](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L1045-L1052)、[self_repair_worker.py:1206-1208](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L1206-L1208)
- **具體情境**：
  1. `waiting_quota()` 冇似 `retryable()`（[133 行](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/notice_intake.py#L133)）限定 `status == 'needs_opus'`：若寫手覆 `NO_FIX: no quota on upstream API`（`status='no_fix'`），會誤觸 `waiting_quota`。
  2. Astra（`review`）出模糊 verdict 或單次失敗（未夠連續 2 次失敗、`route('review')` 仍回 `'review'`）時，第 822 行返回 `reason='no quota for Sol fallback'`，被 `waiting_quota()` 當成冇額度。另若首審已經係 `review_sol` 而失敗，第 819 行唔會退去 `b_review`（Neon）。
  3. 迴圈因 `waiting_quota` `break` 後，第 1049 行仍無條件呼叫 `self.rescue()`。
  4. 最後一道後備 Sonnet 若撞 Claude 用量上限（`is_error: true` 或 rc=1），`sonnet_run` 拋出 `command failed: claude: ...`，`waiting_quota()` 返 `False`。
- **會出咩錯結果**：非額度失敗／`NO_FIX` 會提早中止當日其餘事故並誤報 `waiting_quota`；真冇額度時 `rescue()` 又再浪費一次 `route`（甚至喺問題 1 情境再空燒一次 Gemini）兼把 `waiting_quota` 計數多加 1；反之當日只有 1 單而 Sonnet 撞用量上限時，`worker-latest.json` 仍報 `status: 'succeeded', waiting_quota: 0`，並消耗 1 次 `interruptions` 重試上限。
- **嚴重程度**：**中高（Medium-High）**

#### 5. 第 1 輪 Luna 失敗轉 Sonnet 後，第 2 輪（`FIX`）會再派返壞咗嘅 Luna 並因 dirty worktree 拒絕再轉 Sonnet
- **檔案:行**：[self_repair_worker.py:443-452](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L443-L452)、[self_repair_worker.py:782-785](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L782-L785)
- **具體情境**：第 1 輪 `pick_writer` 揀 Luna（`chore`），Luna 失敗且未改檔（1 次失敗未夠 `HEALTH_FAIL_STREAK=2` 標 `bad`），於是轉由 Sonnet 改檔；覆核回覆 `FIX` 進第 2 輪。
- **會出咩錯結果**：第 2 輪重呼 `pick_writer` 仍揀返 `chore`，若 Luna 再失敗，第 449 行見到第 1 輪 Sonnet 留下嘅改動（`git status --porcelain` 非空），就唔肯轉返 Sonnet 而直接把差少少就完成嘅修復判做 `needs_opus`。
- **嚴重程度**：**中（Medium）**

#### 6. `never_started()` 清理 `worker-state.json` 時冇保護已用過嘅 `sonnet` 標記；`main()` 依賴 `try` 塊內 import
- **檔案:行**：[self_repair_worker.py:454-459](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L454-L459)、[self_repair_worker.py:591-603](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L591-L603)、[self_repair_worker.py:632-636](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L632-L636)、[self_repair_worker.py:1188-1208](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/self_repair_worker.py#L1188-L1208)
- **具體情境**：
  1. 今日某單已經跑完 Sonnet（`worker-state.json` 寫咗 `sonnet: True`），但後續覆核（例如 Neon 用 `agy`，`tool_env()` 冇查 `agy`）或步驟報錯含 `'唔喺 PATH'`。同日下一轉 `process()` 跑 `never_started(item)` 時會將該 attempt 連同 `sonnet: True` 刪走。
  2. `main()` 第 1190 行喺 `try` 內 `from shared_wong_choi import notice_intake`，第 1206 行喺 `try` 外直接用 `notice_intake.waiting_quota`（若前面 import 失敗且 `Worker` 未再報錯會 `UnboundLocalError`）。另第 459 行寫死 `{'attempts': attempts}` 會丟棄未來任何其他頂層 key。
- **會出咩錯結果**：場景 1 會重置當日 Sonnet「每日最多 1 單」限制，同一日每 30 分鐘重複開 Sonnet 燒額度；場景 2 屬較低機率嘅防禦漏洞。
- **嚴重程度**：**中（Medium）**

#### 7. 新增測試冇真正驗到關鍵路徑同跨家族／端到端行為
- **檔案:行**：[test_self_repair_worker.py:1270-1403](file:///Users/imac/wt/wc-srbackup/.agents/skills/shared_wong_choi/tests/test_self_repair_worker.py#L1270-L1403)
- **具體情境**：
  - `test_neon_reviews_when_codex_is_out_but_never_its_own_family`（1379-1387）用 `Routes(review=neon)` 時 `heavy` 預設係 `('sonnet', 'claude')`，冇測真實 `heavy=('work', 'gemini')`＋`review=('b_review', 'gemini')`，所以完全漏捉問題 1；亦冇驗 `b_review` 有否傳 `--provider gemini`、冇測 Astra 失敗退去 Neon 及兩輪換寫手。
  - `test_luna_writes_before_sonnet_and_is_told_to_use_codex`（1362-1369）用預設 `review=('review', 'codex')`，直接驗咗同家族（Codex Luna＋Codex Astra）過關。
  - `test_the_run_record_says_it_is_waiting_for_quota`（1390-1403）整個 mock 走 `Worker`，冇經真 `run_day()`＋`rescue()` 驗重覆計數；`notice_intake.waiting_quota()` 亦冇對 `no_fix`／`Sol fallback` 做單測。
- **會出咩錯結果**：上述邏輯同安全缺陷全部逃過單元測試。
- **嚴重程度**：**中（Medium）**

---

### 未確定／要總指揮判斷嘅事項
1. **Codex 寫手（Terra／Luna）由 Codex（Astra／Sol）覆核係咪有意豁免**：原有程式一直容許 Terra→Astra，但 `AGENTS.md`（12-20）同 `codex_delegate.py:1613` 已明確定義 `codex=openai` 唔准自審，今次 brief 亦重申「寫手同覆核唔可以同一家族」。請拍板要嚴格全部跨家族（`route review --writer <family>`＋`quota` 禁 Codex 審 Codex），定係明文記錄例外。
2. **Sonnet 寫手隔離層級**：本機 `claude -p --permission-mode acceptEdits` 冇 OS 級只讀／只寫邊界；係咪接受只靠 prompt＋`--tools`（若接受，仍建議至少補 `--disable-slash-commands`、隔離 settings／`USER`、stdin 傳 prompt、`DEVNULL`），定係加 macOS `sandbox-exec`／改由其他已沙盒化寫手承擔。
3. **本輪未跑 `git diff` 及 `pytest`**：上述所有結論均基於靜態讀碼；修完後須由總指揮跑完整 `./檢查.sh` 實測驗證。

VERDICT: FIX
