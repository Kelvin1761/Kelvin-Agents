# 雲端總指揮工作單（2026-12-25）

你係雲端總指揮。Kelvin 會用電話跟住呢個對話；全程港式中文人話，短句。

**第一步**：開 `claude-cloud-orchestrator-20261225` 分支，寫一個 `docs/plans/2026-12-25-cloud-status.md` 並推上 GitHub，證明讀寫都得；推唔到就即刻停並講清楚原因。

然後讀 `AGENTS.md`，照下面次序做，每份讀自己嘅工作單：
1. `review-fixes.md`（三批覆核修正）
2. `dash-merge.md`（dashboard 新版面同 QP 過關合併）
3. `nba-sgm-eval.md`（NBA 新模型同里程碑 SGM 評估工具）
4. `colab-detached.md`（Colab 斷線續跑）
5. `small-fixes.md`（三個細修）
6. `infra-prereview.md`（只做未喺第 1 項處理嘅批次：selfupd、rota、i207）

`au-blend.md` 已經有另一個 session 做緊，**唔好做、唔好改佢條分支**。

規矩：
- 獨立嘅工作可以分派俾子代理同時做，但每份用自己嘅 worktree 同分支，唔准兩個同時改同一批檔。逐份收貨：讀 diff、自己跑測試。
- 每做完一份就 commit＋push，並更新狀態檔（完成／未驗證／卡住），咁樣中途停咗都唔會冇晒。
- 唔准改或者推 main，唔准開 PR 合併，唔准行 `./保存.sh`，唔准發 Telegram，唔准改評分公式、放寬檢查閘、郁 launchd。雲端冇真資料，唔准扮驗過。
- 改入分、真錢、付費、刪資料要 Kelvin 決定嘅嘢，記落狀態檔，繼續做其他。
- 全部做完就停，列出每條分支、測試結果同本機要跟進嘅嘢。
