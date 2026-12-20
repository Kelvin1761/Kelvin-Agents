---
name: codex-delegate
description: 'Four-way balance-mode & dual-orchestrator delegation across Claude (Opus/Sonnet/Haiku), Codex (Terra/Sol/Astra/Luna), Gemini Pro (Neon/Hydrogen via agy), and Google Colab CLI (200 CU/mo). Use proactively whenever routing tasks, checking quotas, dispatching read/write workers, running B-grade cross-family reviews, or offloading heavy compute.'
---

# codex-delegate（四方 Balance Mode ＋ 雙總指揮）

Kelvin 2026-12-04 升級：**Claude Opus 繼續做預設總指揮**；訂咗 **Google AI Pro** 同裝咗 **Colab CLI** 後，重開 Gemini Pro（Neon／Hydrogen 分級）入日常，並支援喺 Claude 額度爆滿時改由 **Gemini Orchestrator / Neon** 接手做總指揮（`--orchestrator gemini`）。

**Kelvin 2026-12-20 更新**：Helium 係主力，quick／scan／third／chore 用 Helium，sprint／b_write 同新增 work 用 Helium high；日常後備 Hydrogen，sprint／b_write 型號缺席時後備 Neon，再退 Codex。Helium 429 即時重試 Hydrogen；兩者各自記冷卻時間，Hydrogen 亦 429 才退 Codex；兩者是否共用額度未知。Gemini 寫入唔准行 shell，測試由總指揮跑或直接揀 Terra。盲測 medium／high 兩題已知答案全對，質素不低於 Hydrogen、速度相若，證據 `/private/tmp/claude-501/s/685317910620/scratchpad/helium/`。B 級獨立覆核維持 Astra → Sol → Neon → Opus，Helium 未另經盲測前唔准做 B 級覆核。以下舊分工如有衝突，以此更新為準。

## 1. 開工先睇四邊額度（Claude ＋ Codex ＋ Gemini Pro ＋ Colab CU）

先用 `mcp__ccd_session_mgmt__get_usage` 攞 Claude「Weekly · all models」同「5-hour limit」各自嘅 `percentUsed` 同 `resetsAt`，再跑：

```bash
python3 .agents/scripts/codex_delegate.py status --claude-weekly <percentUsed> --claude-resets <resetsAt> --claude-5h <percentUsed> --claude-5h-resets <resetsAt>
python3 .agents/scripts/colab_llm.py status
```

| 分工模式 | 幾時 | 做法 |
|---|---|---|
| `offload-max` | Claude 快過時間 ≥10pp 或 ≥85%；或 Codex 有充裕額度 | 查詢／掃描／A 級改檔先派 Gemini Pro（Hydrogen／Neon）；重活／shell 派 Terra；B 級覆核派 Astra（Sol 次選，再選 Neon）；重算圖／回測派 Colab CLI |
| `balanced` | 各方正常 | 四方各司其職：Gemini Pro 做日常掃描／快改檔、Terra 做重活／shell、Astra 把關（Sol 後備）、Colab 做重計算、Opus 做總指揮與判決 |
| `offload-light` | Claude 同 Codex 都 tight | 日常盡量交 Gemini Pro 或 Colab CLI；Codex 只派 `review`/`quick`/`chore` |
| `keep-claude` | Codex tight、Claude 仲好鬆 | 查詢／掃描先 Gemini Pro，日常交 Sonnet／Haiku subagent，Codex 留畀 Astra 覆核 |
| `use-codex` | Codex ≤3 日重置仍有餘（`use-codex`） | 日常 Codex 行先、系列預算放寬；Sol 補覆核、Astra 提早審計 |
| `use-claude` | Claude ≤3 日重置仍有餘 | 日常交 Sonnet／Haiku 或 Opus 自己做；覆核照派 Sol／Astra |
| `claude-only` | Codex 停派 | 日常先派 Gemini Pro（唔得先 Haiku／Sonnet）；B 級覆核派 Gemini Neon 或 Opus 自己做 |
| `use-colab` | 月底最後 7 日剩 ≥60 CU（或下半月剩 ≥180 CU） | 主動將重型回測、消融、Blender GPU 算圖、Colab `Qwen2.5-14B`（14B 4-bit 喺 T4 跑；高級卡經常 503 要排隊，預設 T4）掃描卸載去 `colab run` |

> 2026-12-09 Kelvin 批：Codex 同時最多 3 單；Gemini Neon 可做 A 級細工（sprint／b_write；B 級仍要 Astra／Sol 獨立覆核）；Hydrogen 仍留畀自動化。

### Colab 優先（Kelvin 2026-12-07）

- **唔設每日 CU 目標**：凡適合 Colab 嘅工作一律先用 Colab，用晒先輪到 AI 額度。
- **適合**：確定性運算（回測、walk-forward、消融、bootstrap、ML、大語料統計、Blender）＋批量 LLM 抽取／分類／篩選（輸出由 Python 核）。
- **唔適合**：要讀改 repo 嘅 agent 工作、獨立覆核、Kelvin 睇嘅文字。
- **資料規矩**：holdout、`~/.wongchoi_*` 鑰匙、帳密、資料根、`WongChoiControl` 唔准上 Colab；只上 dev／合成／公開資料。
- **執行方式**：用 `colab run` 一次性跑完即停機；GPU 冇位（A100／L4 503）就用 T4 或 CPU。

## 1b. 派工前先 `route`（支援雙總指揮）

```bash
# 預設：Claude Opus 做總指揮
python3 .agents/scripts/codex_delegate.py route --claude-weekly <%> --claude-resets <ISO> --claude-5h <%> --claude-5h-resets <ISO>
python3 .agents/scripts/codex_delegate.py route <lookup|big-read|edit|feature|heavy|3d|review|design|arbitrate|compute> --claude-weekly <%> --claude-resets <ISO> --claude-5h <%> --claude-5h-resets <ISO>

# 後備：Claude 爆額時，由 Gemini Orchestrator / Neon 做總指揮
python3 .agents/scripts/codex_delegate.py route --orchestrator gemini
```

- **B 級覆核跨家族鐵律**：
  - Claude 做總指揮時：`Astra (Codex review)` → `Sol (Codex review_sol)` → `Neon (Gemini b_review, xhigh)` → `Opus`。**絕不落到 Hydrogen／Sonnet**。
  - Gemini Orchestrator / Neon 做總指揮時：Neon／Orchestrator 可寫 B 級 code（`b_write`），但 `review` **先用獨立 `Astra (Codex)`，次選 `Sol (Codex)`，再選 `Opus`，絕不自我覆核**。

## 2. 四方角色與模型分級

| 角色 | Provider / 模型 | 派咩 | 唔派咩 |
|---|---|---|---|
| **quick / scan** | Gemini Helium（唯讀） | 搵 code／pattern、讀大批 log／語料／實驗記錄（429 先試 Hydrogen，再退 Codex `quick` Luna） | B 級覆核、寫檔 |
| **chore** | Gemini Helium（寫入，僅改檔） | 改名、格式、docstring、照樣板加測試（行唔到 shell；後備依次 Hydrogen、Luna chore、Terra、Sonnet、Opus） | 改模型邏輯 |
| **sprint / work** | Gemini Helium high（寫入，僅改檔） | A 級快手 feature／批量改／測試（退返 Terra） | B 級且需執行 shell 測試嘅改動（派 Terra） |
| **b_write** | Gemini Helium high（寫入，僅改檔） | Gemini 主導下寫 B 級改動（完成後**強制經 Astra／Sol／Opus 獨立覆核**） | 未經覆核就當過關 |
| **b_review** | Gemini Neon xhigh（唯讀） | B 級獨立覆核後備（當 Astra 同 Sol 不可用或 Claude 寫嘢要跨家族覆核時用） | 唔准用嚟審 Gemini 自己寫嘅 code |
| **grunt** | Codex Terra 最新（寫入） | 要跑 shell／pytest、大型實作、重構、3D／Blender `bpy`（預算 45pp/週） | 自己拍板 KEEP／REJECT |
| **analyze** | Codex Terra 最新（唯讀） | 安全分析不可信數據（自學覆盤、調查、維修診斷，預算 45pp/週） | 改任何檔案 |
| **review** | Codex Astra 最新（high、唯讀） | **B 級首選把關**：leakage、實驗結論、diff | 代判 KEEP／REJECT |
| **review_sol** | Codex Sol 最新（high、唯讀） | B 級覆核次選（10pp/週） | 代判 KEEP／REJECT |
| **design / deep** | Codex Astra 最新（唯讀） | C 級架構／實驗設計、難題、真分歧終審（與 review 共 35pp/週） | 日常細工 |
| **quick / chore** (Codex) | Codex Luna 最新 | 唯讀／簡單機械改動（Gemini 停派時自動兜底） | 複雜邏輯 |
| **compute** | Google Colab CLI (`colab`) | 200 CU/月：重型回測、消融、ML 訓練、Blender 無頭 GPU 渲染、Plan B-2 開源 LLM（用 `colab run` 跑完即停；高級卡經常 503 要排隊，預設 T4；14B 4-bit 喺 T4 跑） | 長開閒置 VM 燒 CU |

## 3. Google AI Pro 全套配額善用清單

1. **Antigravity CLI (`agy`)**：Neon + Hydrogen + Orchestrator（唔用 Flash/Lite）。
2. **Colab CLI (`200 CU/月`)**：見 `.claude/skills/colab-operator/SKILL.md` 及 `.agents/scripts/colab_llm.py`。
3. **Google Cloud `$10/月` Gemini API Credit**：如果設定 `~/.wongchoi_gemini_api.env`（`WONGCHOI_GEMINI_API_KEY=...`），自學覆盤 `review_ai.py` 會喺 `agy` 429 時先試官方 Gemini API，唔浪費任何 Pro 贈送額度。
4. **Google Flow (`1,000 credits/月`)**：用於 HK 賽馬遊戲概念圖、騎師綵衣紋理、夜賽天幕、音效與宣傳片（見 `.claude/skills/hk-racing-3d-blender-threejs/SKILL.md`）。
5. **NotebookLM + 5 TB Cloud Storage**：大份 PDF／賽規文檔研讀同非即時大型媒體歸檔（注意：Wong Choi 生產排程依然唔讀寫 Google Drive 本機掛載，見 `AGENTS.md`）。

## 4. 自學系統降級鏈（`review_ai` / `review_investigator` / `self_repair_triage` / `health_sweep`）

- **每日覆盤寫手 (`review_ai.py`)**：`Hydrogen → (官方 Gemini API 若有設) → Terra (analyze, 唯讀) → Luna (quick, 唯讀) → Sonnet → Plan B-2 (Colab T4 Qwen2.5-7B) → Plan B-1 (Python 確定性港式中文摘要 + 自動排隊補跑)`。
- **每週總結 (`review_ai.py weekly`)**：`Opus → Neon (b_review) → Terra (analyze) → Sonnet → Colab T4 (Qwen2.5-14B 4-bit；高級卡經常 503 要排隊，預設 T4) → Python 確定性週報 (.fallback.md)`。
- **個案調查員 (`review_investigator.py`)**：`Hydrogen → Luna (quick) → Terra (analyze) → Sonnet → Colab T4 (Qwen2.5-7B)`。
- **自動維修診斷／健康巡查 (`self_repair_triage.py` / `health_sweep.py`)**：`Hydrogen → Terra (analyze) → Luna (quick) → Sonnet`。

## 5. 寫 brief、派工、收貨

- 寫入任務只跑相關 pytest 同 `./檢查.sh --quick`；xhigh 預設 3600 秒，失敗摘要寫入 `--out`，逾時會通知 primary。

- 寫入角色**必須喺獨立 git worktree** 跑（`--cd <worktree>`），主 checkout 禁止寫入；唯讀角色亦避免喺 repo 以外留寫入權。
- 收貨後必評分：`python3 .agents/scripts/codex_delegate.py grade accepted|rework|redo --note "<一句>"`（同秒並行撞 ts 時用 `--thread <thread_id>` 或 `--title "<完整 title>"` 揀 run；`--run`／`--thread`／`--title` 只准揀一個）。
- **A6 balance 檢討（Opus 2026-12-16，14 日收貨率：Terra 75%（136 要改）、Sol／Astra 100%、Neon 91%）**：
  - **brief 要預先拍板分岔位**：Terra 要改嘅大部分唔係寫錯，而係停喺「要總指揮判斷」（資料來源、能唔能改排程 Python、校準參數邊度攞、dev 截止日適唔適用）。寫 brief 時先答晒呢啲；brief 尾加一句「遇到未講明嘅分岔：揀最保守、唔改分數嘅做法做落去，報告列明你揀咗咩」。
  - **一單只做一件可驗收嘅事**：多步接駁（抽取＋shadow＋tracker＋dashboard）Terra 通常只做頭一兩步；拆成每單一步，或者 brief 寫明「今次只做 X」。
  - **Gemini 寫入角色（sprint／b_write／chore）headless 跑唔到 shell、讀唔到 `--cd` 以外**：只派純改檔、唔使讀 `~/WongChoiData`、唔使自己跑測試嘅工作；測試由總指揮跑。要跑測試或者讀資料根嘅一律派 Terra（12-16 兩次失敗：read_file 被拒、command 被拒）。
  - 新 worktree 分支名撞舊本地分支會令 `worktree add` 失敗而派工跑去錯路徑 —— 派之前確認 worktree 真係建立咗。
- 詳見 `AGENTS.md` 嘅「Claude 主導、Codex 分擔」規則。
