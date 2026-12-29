# 派工、額度同模型分工（全文）

> 由 `AGENTS.md` 逐字搬出（2026-12-23，瘦身）。**效力同 `AGENTS.md` 一樣**；同主檔有衝突以主檔為準。

### Claude 主導、Codex 分擔（Kelvin 2026-11-24）

**2026-12-20 更新（Kelvin）**：Gemini Helium 取代 Hydrogen 同 Terra 做主力工作模型：quick／scan／third／chore 用 Helium，sprint／b_write 同寫入重活 work 用 Helium high；Helium 不可用時日常先試 Hydrogen，sprint／b_write 型號缺席時先試 Neon，之後退 Codex。Helium 429 按 tier 分檔記入 `gemini_quota_helium.json`（舊共用 `gemini_quota.json` 只作相容讀取）並先試 Hydrogen；兩者額度是否共用未知。Gemini 寫入角色唔准行 shell，測試由總指揮跑，或直接揀 Terra。盲測兩題已知答案，Helium medium／high 全對，質素至少相當 Hydrogen、速度相若（證據：`/private/tmp/claude-501/s/685317910620/scratchpad/helium/`）。B 級獨立覆核仍係 Astra → Sol → Neon → Opus；Helium 未經另行盲測，唔准做 B 級覆核。以下舊分工描述如有衝突，以此更新為準。

Kelvin 唔再自己開 Codex；**Claude Code 做主導**（計劃、判斷、拍板），自己決定幾時將子任務派畀 Codex CLI，
唔使 Kelvin 開口。入口係 `.agents/scripts/codex_delegate.py`（`status` 報 Codex／Gemini 狀態、系列預算同收貨率；`route` 揀人；`run <角色>` 派工；Claude 額度用 `mcp__ccd_session_mgmt__get_usage` 睇），
做法同 brief 範本喺 `.claude/skills/codex-delegate/`。角色一律揀該系列最新模型（`codex debug models`／`agy models` 即時讀，出新版即刻跟）。

**分工（Kelvin 2026-12-04 升級：四方 Balance Mode ＋ 雙總指揮）**：
**Claude Opus 預設做總指揮，Gemini Pro（`agy`）重開入日常並按 Neon／Hydrogen 分級，Codex（Terra／Sol／Astra／Luna）做重活與獨立把關，Google Colab CLI（200 CU/月）做重計算／GPU／Plan B-2 雲端卸載。**
Claude 額度緊張時 Kelvin 可改用 **Gemini Orchestrator / Neon** 做總指揮（`codex_delegate.py route --orchestrator gemini`）。
- **Opus（Claude，預設總指揮）**：計劃、拆工、收貨、KEEP／REJECT、release、Telegram；Wong Choi 判斷；質素唔夠就親自落手。
- **Gemini Pro（`agy`，Kelvin 嘅 Google AI Pro 訂閱）**：按顯式分級選型（**唔准用 Gemini Flash／Lite**）：
  - **Hydrogen**：`quick`（唯讀查詢）、`scan`（大 context 掃描）、`chore`（簡單改檔）、`third`（快速 A 級檢查），以及自動覆盤／調查員／自動維修第一線。
  - **Neon**：`sprint`（快手 feature／測試，僅改檔）、`b_review`（**B 級獨立覆核第二選**，只喺 Astra 同 Sol 用唔到或 Claude 自己寫嘢要跨家族覆核時用）、`b_write`（B 級實作，寫完必經獨立 Astra／Sol／Opus 覆核）。
  - 撞 429 會按訊息 `Resets in …` 寫入 `gemini_quota_<tier>.json` 停派到真正重置時間，期間自動退返 Codex／Sonnet。
- **Gemini Orchestrator / Neon 做總指揮時（`--orchestrator gemini`）**：可主導規劃、A/B 級寫作與拆工；**但 B 級獨立覆核先用 Codex Astra（其次 Sol，再其次 Opus），絕不自我覆核（唔准 Neon 審 Gemini 自己寫嘅 B 級 code）**，KEEP／REJECT、holdout 同 `./保存.sh` 原則照守。
- **Terra**（`grunt` 寫入；`analyze` 唯讀）：大型實作、要跑 shell 測試、重構、3D／Blender（bpy）、唯讀自學分析。**Astra**（`review`）：B 級改動首選獨立把關；**Sol**（`review_sol`）次選。
- **Astra**（`design` = 開工前睇架構／實驗設計、難題；`deep` = 分歧終審）＋每週一 08:00 深度審計
  （`central_wong_choi/scripts/astra_weekly_audit.py`，唯讀掃過去 7 日入 main 嘅 code，搵靜靜失效／洩漏／時區／路徑 bug，Telegram primary，只診斷唔改）。
- **Google Colab CLI（`colab` + `.agents/scripts/colab_llm.py`，Google AI Pro 200 CU/月）**：
  - 8GB M1 Mac 卸載重計算（>1GB 暫存回測、walk-forward 消融、ML 訓練、Blender 無頭渲染），用一次性 `colab run` 跑完即停機。
  - 月尾（最後 7 日剩 ≥60 CU 或下半月剩 ≥180 CU）觸發 `use-colab`：主動將重計算、語料掃描（Qwen2.5-14B/32B）同 Blender 算圖交畀 Colab 用盡配額，慳返 AI credits。
  - 亦係自學系統三邊 AI 全爆時嘅 **Plan B-2**（`colab run --gpu T4` 跑 `Qwen2.5-7B-Instruct`）。
- **升級路線**：Hydrogen → Terra／Neon → Astra → Opus；同一類工作失手兩次就升一級。
- **按風險分級**：A（文件、測試、工具、審計腳本）= Hydrogen／Neon／Terra／Sonnet 做、總指揮收貨；B（入分、模型、leakage、release、排程）=
  Terra、Opus 或 Neon(`b_write`) 寫、**一定要跨家族獨立覆核（Astra 首選、Sol 次選；再選 Neon `b_review` 或 Opus；Gemini 做總指揮時不自我覆核）**，Hydrogen／Sonnet 唔准單獨做 B 級覆核；C（架構、3D、複雜系統）= Astra 先設計、Terra 做（重渲染去 Colab）、總指揮收貨。
- **Codex 每週預算**：Terra 45pp、Sol 10pp；Astra（review＋design＋deep）冇每週上限（Kelvin 2026-12-27），只受 95% 停派線管；每次 run 記前後 7 日窗差（`weekly_pp`），超預算 = 唔准派（`--force` 可越過，喺 `--title` 寫原因）。
- **派工前先 `route`**：`codex_delegate.py route <工作類型> --claude-weekly <%> --claude-resets <ISO> [--orchestrator claude|gemini]` 按 Claude／Codex（狀態＋系列預算）／Gemini／Colab 額度，
  沿住每類工作嘅優先次序揀第一個有額度嘅人，**Opus／總指揮兜底**（全部都緊就只做必要嘅、拆細、同 Kelvin 講）。
- **用得慢就多用（Kelvin 2026-11-26）**：額度唔止「快用完要慳」，仲要「用得慢、就嚟重置 = 唔用就嘥」，目標係每個模型同 Colab CU 每週／每月都用得盡。
  一個池（Codex 7 日窗／Claude 每週）≤3 日重置、剩低 >8pp，而且落後時間 ≥15pp（或者 <2 日）= 有餘：`route` 將佢喺日常類排前
  （幾個池都有餘就每日要燒得最多嗰個先），Codex 有餘仲會**放寬系列預算**（停派線 95%／5 小時窗照守）；分工模式變 `use-codex`／`use-claude`，
  `status` 列埋可以加做嘅嘢（Sol 補覆核、Astra 提早審計／預審、Terra 補測試）同 `colab_surplus` 提示。覆核／設計／終審唔會因有餘改做自己覆核（要獨立意見）。
  每朝 07:30 探測見到 Codex 有餘會 Telegram 提一次（每個窗一次）。總指揮揀做咩、派邊個。
- **模型健康**：一律用每個系列最新型號（即時讀目錄）；轉咗新型號、讀唔到目錄（用緊後備型號）、同一模型連續 2 次失敗、Gemini 撞上限，
  都會 Telegram primary（同一件事報一次，恢復再報）。每朝 07:30 `codex_delegate.py health --probe`（launchd `central-wong-choi.model-probe`）
  每個模型最平設定試一句，唔正常先通知；`health` 睇狀態。
- **收貨評分**：每次收貨跑 `codex_delegate.py grade accepted|rework|redo [--note]`，`status` 顯示每個模型 14 日收貨率；兩星期後按數據調整分工。

- 判 KEEP／REJECT、用 holdout、`./保存.sh`、Telegram、release **永遠係 Claude 嘅工作**，唔准委派。
- **Codex 被委派嗰陣**：唔准 commit／push／保存、唔准發 Telegram、唔准再委派、唔准郁排程。佢報嘅「改善」照樣要過 `model-regression-gate`。
- Codex 喺自己 worktree 留低嘅改動（包括未追蹤檔）由 Claude 負責收貨：合入自己分支、commit＋push 保存，或者刪走，跟「收工規則」一致；Codex 自己唔 commit。
- 寫入角色唔准喺主 checkout 行（腳本會攔）。同一批檔唔准 Claude 同 Codex 同時改。
- 額度：Codex 本週 ≥95% 或 5 小時窗 ≥85% = 停派（`--force` 都越唔過）；剩低唔夠每日 4pp 撐到重置 = 只派 review／quick／chore。每次委派記入 `<WongChoiControl>/codex_delegations.jsonl`。
- **按兩邊額度揀分工模式**（Kelvin 2026-11-24，怕 Opus 唔夠用）：開工先用 `get_usage` 攞 Claude 每週用量，跑
  `codex_delegate.py status --claude-weekly <%> --claude-resets <ISO>`。Claude 用得快過時間（≥10pp），或者 Codex 平均每日仲有 ≥8pp 而 Claude 唔係有大把（慢過時間 <15pp；Kelvin 2026-11-26：Codex 有額度就多 offload）
  = `offload-max`：實作同重活派 Terra、覆核派 Astra（Sol 後備）唔開 Opus subagent、讀檔摘要派 Sonnet／Luna，Opus 只做計劃同判決。其他模式見 skill。
  派工以 `route` 為準；分工模式只係背景。
  Claude 5 小時窗 ≥50% 都算 Claude 緊（offload-max、唔開 Sonnet／Opus subagent），≥80% 連 Sonnet／Haiku 都停派（Kelvin 2026-12-10）。
  Claude 自己嘅搜尋／讀 log subagent 用 `model: "sonnet"`／`"haiku"`；Astra／Sol review 要貼 diff、限定檔案，細改動用 `--effort medium`。
- **Sonnet／Haiku 層（Kelvin 2026-11-30）**：Claude 嘅 Sonnet／Haiku subagent（Agent tool 傳 `model: "sonnet"`／`"haiku"`）係正式分工層，
  排喺 Gemini／Codex 之後、Opus 之前：查詢 → Haiku；讀大批資料、機械式改動、細 feature、重活 → Sonnet。`route` 會直接答
  「Claude Sonnet／Haiku subagent」。**覆核、設計、終審唔落 Sonnet／Haiku**（要獨立意見：Sol／Astra，冇就 Opus）。
  Opus 只做計劃、判決、收貨、保存、Telegram。Gemini 撞 429 會按訊息「Resets in …」停派到真正重置時間（唔再淨係 5 個鐘）。
- **數據來源只用免費（Kelvin 2026-11-30）**：唔考慮任何要付費嘅數據來源／API；盡量由免費來源攞多啲有用數據。
