# Colab 斷線續跑
分支：`claude-colab-detached-cloud-20261225`。先讀 `AGENTS.md`、`docs/agent-guide/colab.md`。
問題：`.agents/scripts/colab_job.py` 而家係 new → upload → install → 本機同步等 exec → download → stop。屋企一斷網，exec 甩線，單要重跑。
要做：加一個預設關嘅「detached」模式。程式喺 Colab 部機背景執行，寫 stdout、心跳、結束碼；本機只係隔一排連返去睇，斷線唔當失敗，連返之後收結果、核對齊檔先停機。要處理：部機已被回收、程式死咗冇寫結束碼、結果寫到一半、本機程序重開之後認返舊 session、逾時、同一單唔可以跑兩次、一定要有機會停機（唔好漏燒額度）。
守門（上傳名單、holdout、賠率、大小上限、GPU 保留時段）全部照舊。唔好改 `colab_queue.py`（另一個 session 改緊），要改咩就寫低接駁建議。用假 colab CLI 寫測試，測試喺 `.agents/scripts/tests/`。
未知：Colab 冇人連住時部機留唔留得住，本機另有測試，唔好假設得。

限制：唔准改 main、唔准行 `./保存.sh`、唔准發 Telegram、唔准郁 launchd、唔准改評分公式或者放寬任何檢查閘。雲端冇資料根，未用真資料驗過嘅嘢唔准寫「已驗證」。每階段 commit＋push 去自己分支。測試全綠先算完成，並跑 `python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9`。最後寫 `docs/plans/2026-12-25-<名>.md`：做咗乜、測試結果原文、未驗到乜、本機要跟進乜。commit 尾行 `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`。全程港式中文。
