# 預先檢查五批系統修正

背景：Wong Choi 有五批系統修正喺本機 worktree 寫好，等 Codex 額度 12-27 重置先做到正式獨立覆核。Kelvin 今日 12:15 起屋企斷網，要求盡量用雲端做嘢；呢個 session 只掂到 GitHub code。預先搵走 bug，返網後本機總指揮做一次正式覆核就可以發佈，慳返來回輪數。

五批系統修正已寫好但未覆核。逐批由備份分支重建到最新 `origin/main`，搵 bug、修好、補測試，每批推去自己嘅新分支。先讀 `AGENTS.md`。
備份分支 → 新分支：
1. `claude-wip-lockrace-20261225` → `claude-cloud-lockrace-20261225`：macOS 多線程同時開鎖檔會誤報搵唔到檔（`shared_wong_choi/dev_pack_verifier.py`）。
2. `claude-wip-srbackup-20261225` → `claude-cloud-srbackup-20261225`：自動維修冇 Gemini／Codex 額度時改用後備寫手（`self_repair_worker.py`、`notice_intake.py`）。
3. `claude-wip-selfupd-r8-20261225` → `claude-cloud-selfupd-20261225`：生產版自動更新唔好喺排程中途換 code（`wongchoi_self_update.py`、`release_automation.py`、`run_au_daily_schedule.sh`）。
4. `claude-wip-rota-r8-20261225` → `claude-cloud-rota-20261225`：每週輪值成績單（`weekly_scorecard.py`、`colab_queue.py` 等）。佢同第 2 批都改 `notice_intake.py`，要寫低合併次序同點合。佢嘅 `static_template.html` 改動另一個 session 會撞，套唔到就只保留後端並寫低。
5. `claude-wip-i207-20261225`（疊喺第 4 批上面）→ `claude-cloud-i207-20261225`：Colab 隊列壞單唔好拖停成轉。
做法：`B=$(git merge-base <備份> origin/main)`，`git diff --binary $B <備份>` 套落新分支。每批逐行讀 diff，諗真實失敗情況（併發、進程被殺、狀態檔寫一半、時區、額度用完、網絡斷、macOS 同 Linux 分別），寫重現測試先修。只修呢批範圍內嘅問題；測試用 `.agents/scripts/tests/` 同 `.agents/skills/shared_wong_choi/tests/`（後者單獨跑要 `PYTHONPATH=.agents/skills/shared_wong_choi:.agents/skills`），並跑 `python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9`。
限制：唔准放寬任何檢查閘、覆核要求、停派線或者監控；唔准改評分；唔准改 main、唔准行 `./保存.sh`、唔准發 Telegram、唔准郁 launchd。呢次只係預先檢查，唔算正式獨立覆核，唔好寫「覆核通過」。
完成標準：五個分支都推咗（做完一批推一批），`docs/plans/2026-12-25-infra-prereview.md` 放喺第 2 批分支，逐批列：搵到乜、修咗乜、測試結果原文、未驗到乜、建議發佈次序。commit 尾行用 `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`。全程用港式中文。
