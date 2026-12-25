# 三個細修
分支：`claude-small-fixes-cloud-20261225`。先讀 `AGENTS.md`。每個修正一個 commit，先寫重現測試再改；讀 code 證實唔到嘅就唔好改，照實寫低。
1. `.agents/scripts/wongchoi_paths.py` 約 451 行，同 `docs/experiments/patches/nba_3pm_bb/evaluate.py`、`.agents/skills/shared_racing/scripts/raw_golden.py` 約 170 行：查讀 JSON 遇到壞檔、括號平衡但內容壞咗時，會唔會靜靜當冇事；會就要出聲報錯。
2. 網球夜班失敗時，診斷攞唔到真 log：`.agents/scripts/job_freshness.py` 約 112 行只睇 `tennis_daily_schedule.log`。令 `tennis-wong-choi/scripts/tennis_daily_schedule.py` 夜班寫一個細 JSON 狀態檔（開始、結束、狀態、錯誤摘要，原子寫入，遮密鑰），診斷優先讀佢。
3. NBA Bet Return 連續失敗「complete production snapshot unavailable」（`.agents/skills/nba/nba_daily_auto/nba_bet_return_job.py` 約 90 行）：讀 code 搵出喺咩情況會出，正式版未有完整快照時應該講清楚等緊乜，而唔係當系統壞。唔准放寬「要完整快照先出注」呢個要求。
唔好改 `colab_queue.py`、`notice_intake.py`、`self_repair_worker.py`、`Horse_Racing_Dashboard/`、任何入分 code。

限制：唔准改 main、唔准行 `./保存.sh`、唔准發 Telegram、唔准郁 launchd、唔准改評分公式或者放寬任何檢查閘。雲端冇資料根，未用真資料驗過嘅嘢唔准寫「已驗證」。每階段 commit＋push 去自己分支。測試全綠先算完成，並跑 `python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9`。最後寫 `docs/plans/2026-12-25-<名>.md`：做咗乜、測試結果原文、未驗到乜、本機要跟進乜。commit 尾行 `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`。全程港式中文。
