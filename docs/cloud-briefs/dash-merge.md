# 合併 dashboard 新版面同 QP 過關

背景：Wong Choi dashboard 第一批樣式已經上線，第二批精選／試驗頁同 QP 過關分別喺兩個 worktree 寫好，兩邊都改同一個大模板，未上線。Kelvin 今日 12:15 起屋企斷網，要求盡量用雲端做嘢。呢個 session 只掂到 GitHub code；返網後由本機總指揮做獨立覆核、用真資料睇過先發佈，所以呢度負責合併、測試同修 bug。

將兩批寫好未上線嘅 dashboard 改動合併到最新 `origin/main` 上面，推去新分支 `claude-dash-merge-cloud-20261225`。先讀 `AGENTS.md` 同 `docs/superpowers/specs/2026-12-24-featured-and-trial-redesign-design.md`（可能喺下面分支入面）。
來源（GitHub 上嘅備份分支）：
- `claude-wip-picksui-r5-20261225`：本日精選、試驗模型頁、退款精選新版面。
- `claude-wip-qpparlay-r5-20261225`：位置 Q 過關、模型組合、NBA 今日表現。
做法：每個分支用 `git merge-base <分支> origin/main` 做底，`git diff --binary <底> <分支>` 套落新分支（`git apply --3way --index`），撞檔就讀明兩邊意思先合併，尤其 `Horse_Racing_Dashboard/static_template.html`、`generate_static.py`。唔准掉走 main 已有嘅第一批新樣式，亦唔准掉走兩批功能。
跟住：
1. 喺 `Horse_Racing_Dashboard/` 跑 `node --test tests/*.mjs`（Node 20）同全部相關 Python 測試（`backend/tests/`、`tests/`），同 main 對比，新紅燈要修到冇；因為雲端冇本機資料而本身紅嘅，寫明邊幾條、main 上係咪一樣紅。
2. 用合成資料影手機闊度（375）同桌面嘅相，睇精選、試驗頁、過關、NBA 今日表現有冇爆版、重疊、字太淺；有就修。唔好安裝要付費嘅嘢。
3. 自己由頭讀一次合併後 diff，搵真 bug（錯數、漏顯示、空白馬名、過期資料當今日），修好補測試。
守則：同一個概念只准一個定義；獨贏同入位機率要出自同一模型；門檻只喺 Python 一處計。唔准改任何評分、排名、機率公式。
限制：唔准改 main、唔准行 `./保存.sh`、唔准發佈 Cloudflare、唔准發 Telegram。
完成標準：分支已推（每階段 commit＋push），`docs/plans/2026-12-25-dash-merge.md` 列明點樣解決撞檔、測試結果原文、修咗乜、未驗到乜。commit 尾行用 `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`。全程用港式中文。
