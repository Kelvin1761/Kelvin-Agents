# 各旺財架構、入口同輸出

> 由 `AGENTS.md` 逐字搬出（2026-12-23，瘦身）。**效力同 `AGENTS.md` 一樣**；同主檔有衝突以主檔為準。

## Current Status

Antigravity 目前最重要嘅兩條賽馬主線已經轉咗做 **full Python pipeline**：

- `HKJC Wong Choi`：100% Python-driven
- `AU Wong Choi`：100% Python-driven

即係話：

- 運行 HKJC / AU 主流程 **唔需要 Gemini**
- 運行 HKJC / AU 主流程 **唔需要任何 LLM**
- 主線分析、scoring、ranking、markdown / CSV 輸出都由 Python scripts 完成

其他目前有實際入口嘅 domain / review workflow：

- `NBA Wong Choi`
- `tennis-wong-choi`
- `HKJC Reflector`
- `AU Reflector`

補充：

- `HKJC Reflector` 同 `AU Reflector` 目前都以 Python unified orchestrator 做主入口
- reflectors 會產生 meeting-level report，同可選 archive review / backtest

如果你係新加入 repo，建議先讀：

1. [`SETUP.md`](../../SETUP.md)
2. [AGENTS.md](../../AGENTS.md)
3. [`.agents/ARCHITECTURE.md`](../../.agents/ARCHITECTURE.md) 了解高層 folder map
4. [`CLOUDFLARE_DEPLOYMENT.md`](../../CLOUDFLARE_DEPLOYMENT.md) 了解另一部機 deploy 條件

## Repo Layout

### Core folders

- `.claude/skills/`
  Claude Code project skills —— 證據紀律（`model-regression-gate`、
  `leakage-audit`、`feature-ablation`、`data-quality-audit`、
  `experiment-review`）同幾個 vendor 返嚟嘅 upstream skill。
  vendor 嗰批唔好手改，改咗就同上游脫節。
- `docs/model-evaluation-contract.md`
  **判決規則同 baseline 嘅唯一真源。** 改佢 = 改把尺。
- `docs/experiments/`
  實驗記錄。開始新假設之前先 grep 呢度。
- `docs/audits/`、`docs/handoff/`
  唯讀審計報告，同俾另一個 agent 獨立覆核用嘅交接。
- `.agents/agents/`
  角色型 agent 定義
- `.agents/skills/`
  各 domain workflow、scripts、resources
- `.agents/scripts/`
  共用 pipeline / utility scripts
- `.agents/archive/`
  舊版快照，只供比對
- `Horse_Racing_Dashboard/`
  dashboard、static snapshot、Cloudflare deploy

## HKJC Wong Choi

### Main entry

- `.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py`

### What it does

`HKJC Wong Choi` 係香港賽馬 pre-race analysis 主 orchestrator。現時主線流程係：

1. 接受 HKJC URL 或現成 meeting folder
2. 如有需要，先用 `hkjc_race_extractor` 抽取全日 race data
3. 跑 `.agents/scripts/run_prerace_pipeline.py` 生成 `Facts.md`
4. 逐場建立 / 更新 `Race_X_Logic.json`
5. 交畀 `hkjc_wong_choi_auto` 做 deterministic scoring、grade、verdict 同輸出
6. 成功後觸發共用 Cloudflare post-success hook

### Supported inputs

- HKJC racecard URL
- 已存在嘅 meeting folder

如果你只想重跑 deterministic auto engine，而唔想再抽資料 / 重建 facts，可直接用：

- `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py`

呢個 auto orchestrator 支援：

- `Race_X_Logic.json`
- 或包含 `Race_*_Logic.json` 嘅 meeting folder

### Typical outputs

- `* Race * Facts.md`
- `Race_X_Logic.json`
- `Race_X_Auto_Analysis.md`
- `Race_X_Auto_Scoring.csv`
- `HKJC_Auto_Scoring.csv`
- `Data_Health.json`
- `Data_Health.md`

### Daily automation

HKJC unattended scheduler：

- `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py`

佢負責休季 racecard watch、賽前 full pipeline、immutable prediction snapshot、
賽後 unified reflector、每週 Telegram review 同 candidate PR approval gate。
候選只會建立 non-draft PR，唔會自動 merge。

macOS launchd 用 `.wongchoi_hk_data_root` 指向 local primary（`~/WongChoiData`）。
Google Drive 鏡像已於 2026-11-21 退役（Kelvin：冇人睇 Drive），見 `AGENTS.md`「Google Drive 已退役」一節。

macOS 安裝入口：

- `.agents/skills/hkjc_racing/hkjc_daily_auto/install_macos_launchd.sh`

### Meeting folder naming

目前 helper 會以以下前綴建立 / 尋找 HKJC meeting folder：

- `YYYY-MM-DD_ShaTin`
- `YYYY-MM-DD_HappyValley`

## AU Wong Choi

### Main entry

- `.agents/skills/au_racing/au_wong_choi/scripts/au_orchestrator.py`

### What it does

`AU Wong Choi` 係澳洲賽馬 pre-race analysis 主 orchestrator。現時主線流程係：

1. 接受 Racenet URL、meeting folder、或者現成 `Race_X_Logic.json`
2. 如有需要，先用 `au_race_extractor` 抽取 racecard / formguide
3. 由 racecard + formguide 生成 `Facts.md`
4. 用 `au_wong_choi_auto/scripts/build_au_logic.py` 建立 deterministic `Race_X_Logic.json`
5. 交畀 `au_wong_choi_auto/scripts/au_auto_orchestrator.py` 做 scoring、ranking、markdown / CSV render
6. 成功後觸發共用 Cloudflare post-success hook

### Supported inputs

- Racenet form-guide URL
- 已存在 meeting folder
- `Race_X_Logic.json`

如果用 meeting folder 直跑 full pipeline，至少要有：

- 每場對應 `*Racecard.md`
- 每場對應 `*Formguide.md`

### Typical outputs

- `*Racecard.md`
- `*Formguide.md`
- `*Race N Facts.md`
- `Race_X_Logic.json`
- `Race_X_Auto_Analysis.md`
- `Race_X_Auto_Scoring.csv`
- `Meeting_Auto_Scoring.csv`

### Meeting folder naming

AU orchestrator 會按資料夾名稱前綴反查 extractor 輸出，建議保留以下格式：

- `YYYY-MM-DD <Venue> ...`
- 或 `YYYY-MM-DD_<Venue>_Race_...`

## Shared Post-Success Deploy Hook

共用 hook：

- `.agents/skills/shared_racing/post_success_hooks/scripts/cloudflare_deploy_hook.py`

目前：

- `HKJC Wong Choi` 成功後會自動嘗試 deploy
- `AU Wong Choi` 成功後會自動嘗試 deploy

控制方式：

- per run：`--skip-cloudflare-deploy`
- env：`WC_DISABLE_POST_SUCCESS_DEPLOY=1`

Deploy wrapper：

- repo root：`deploy.sh`
- actual script：`Horse_Racing_Dashboard/deploy.sh`

## NBA Wong Choi

### Main entry

- `.agents/skills/nba/nba_orchestrator.py`

### What it does

`NBA Wong Choi` 目前有自己嘅 orchestrator，會串連 Sportsbet odds extraction、ESPN 數據抽取、
`nba_engine` 分析、發佈防火牆同 SGM compile。**數據來源只有 ESPN**（stats.nba.com 已於 EXP-20261101-60 退役）。

### 引擎：`.agents/skills/nba/nba_engine/`（EXP-20261103-15 重寫）

| 檔 | 做咩 |
|---|---|
| `model.py` + `config.json` | 三條公式：C（市場＋L10）、S（季度產出率，NB 分佈，唔睇價）、**MS（市場＋S，發佈用嘅 `p_final`）**；S 計唔到就用 C |
| `legs.py` | Sportsbet milestone 線 + ESPN package → 每條腿一行 |
| `banker.py` | 正式穩膽用 C（MS2 聯合機率最高），B2 做 shadow；真 SGM 報價 ≥2.0 先出注 |
| `report.py` | 寫 `Game_<tag>_Full_Analysis.md`（人睇）+ `.market_legs.json`（機器讀，見下面 Current reality） |
| `publish.py` | 發佈防火牆：sidecar 對得上報告、報價有效 ≥2.0、腿仲喺盤、傷停名單新鮮 |
| `run.py` | 單場入口（同舊 `generate_nba_reports.py` 一樣嘅參數） |

- 冇 ML、冇 Monte Carlo、冇 10 因子調整、冇 shadow 欄位。舊引擎逐場 replay 對比：腿 16,934/16,934 一樣、B2 89 場 88 場一樣。
- 改 `config.json` 嘅係數 = 改模型，要過 `model-regression-gate`；`docs/experiments/patches/nba_rebuild/evaluate.py` 可以用 ledger 重跑同一把尺。
- 所有 forward／shadow 測試已於 EXP-20261103-16 中止（冇判決）。
- **大細盤精選（紙上盤，EXP-20261110-01）**：`nba_engine/featured.py` 每場揀一注寫入 sidecar `featured`；dashboard tracking 放喺
  `featured_records`（**唔入** `records`，所以 SGM 嗰行 ROI、穩膽停損、SGM 顯示都唔受影響）；21:00 card 同覆盤文字喺
  `nba_daily_auto/nba_featured_card.py`。改揀注規則 = 開新版本（新 `RULE`），唔准改舊版。
- **朝早唔換注單（Kelvin 2026-12-01，取代 11-11 朝早更新）**：由 2026-12-02 賽日起，21:00 已出嘅 SGM 注單，朝早 final refresh
  唔會替換、唔會作廢（多數注前一晚已落）；21:00 未有注單嘅場朝早都唔補記 —— SGM tracking 只認 production（21:00）快照（Kelvin 2026-12-01「只認 21:00」，87a82908；`Horse_Racing_Dashboard/backend/services/nba_tracking.py` 嘅 `NO_MORNING_CHANGE_FROM`）；精選唔受影響。
  之前賽日嘅朝早更新紀錄（`morning_update`）照保留。SGM 卡同大細盤／網球一樣有 Sportsbet 連結（未結算先出）。
- **S2 shadow（EXP-20261111-05）**：`nba_minutes.py` 計賽前時間特徵 → package `minutes_context` → 每條腿 `p_s2`（sidecar／ledger）。
  **唔入 `p_final`**；forward 判 MS2（S 份額 0.35）對現行 MS。
- **大細盤精選排頂（Kelvin 2026-11-16；SGM「只追蹤」已由 2026-12-22 重開研究取代，見「改模型嘅規矩」）**：dashboard NBA「今日投注」精選放最頂、SGM 放下面；ROI 只計精選（見 `AGENTS.md`「Telegram 收件人同 ROI 格式」一節）。
  **SGM 唔再發 Telegram**（同日，EXP-20261116-09）：21:00／部分場次 SGM card、朝早換單通知、傷停提示、覆盤 SGM 摘要全部停；
  content 只收精選 card、精選覆盤同 ROI 板。dashboard 照追蹤 SGM、穩膽停損照跑（暫停／S3 通知照發 primary）。
  開關：`.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py` 嘅 `SGM_TELEGRAM`（`True` 即恢復）。milestone 腿唔好剷：精選嘅模型機率就係借 milestone 腿嘅 `p_final`。
- **精選原盤收咗 = 照計（D32，Kelvin 2027-01-01；取代 2026-11-17「作廢不計」）**：每次開波前 odds refresh 之後，
  `nba_featured_availability.py` 逐場對返精選嘅「球員 - 項目」大細盤；成個盤冇咗（同場同項目其他球員仲有盤）就寫入當日
  `Featured_Availability.json`（`withdrawn_at` 永久記低）。正式精選（包括補位）**只當資料**：球員有上陣就照 21:00 原線原價
  計輸贏，冇上陣（賽果 void）先退注，未有賽果 = 待結算；紀錄加 `withdrawn_at`／`withdrawn_note`，dashboard 標
  「開賽前已收盤，照計」，content Telegram 一次。舊紀錄照新規則重計（dashboard 每次全量重算；ROI 板下次 postgame 成段重寫，
  或者即刻用 `nba_featured_roi_rebuild.py`，預設預演，`--apply` 先寫）。開關係 `export_tracking(..., settle_withdrawn=True)`，
  只喺 dashboard、postgame（收盤檢查／覆盤／ROI 板）、精選 card、`post_review_sports` 打開；**預設 False = 舊口徑**，
  凍結 forward 評估器（`docs/experiments/patches/nba_featured*`、`nba_ms2_profit`）、shadow 臂（`nba_featured_shadow_record`）、
  `learning_split`、slips 對數照舊「收盤作廢」。只係轉線（`line_moved`）照計；成場冇大細盤（`unknown`）唔下判斷。
- **（歷史）SGM 照發，精選排喺後面（Kelvin 2026-11-10 改決定）**：SGM card 每日照發，「⭐ 大細盤精選（紙上盤）」card 跟喺 SGM 後面；
  覆盤先報 SGM 再報精選；ROI 板分兩行（`nba` = SGM、`nba_featured` = 精選）；穩膽停損照舊檢查。精選仍然係紙上盤、
  forward 測試照跑（F250／F1000）。同日較早嗰個「停發 SGM」決定（5b45a24e）未影響過任何一張 card 就已撤回。

### Supported inputs

- `--date YYYY-MM-DD`
- `--game TEAM_TEAM`
- `--list`
- `--status`
- `--compile-only`

### Typical outputs

- `{YYYY-MM-DD} NBA Analysis/`
- `Sportsbet_Odds_*.json`
- `nba_game_data_{TAG}.json`
- `Game_{TAG}_Full_Analysis.md`
- SGM / banker 匯總報告

### Daily automation

NBA unattended scheduler：

- `.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py`

佢負責 Sydney-time pregame、off-season dormant、immutable prediction snapshot、
post-game reflector、results-backed archive、health／Telegram 同 dashboard deploy。安裝入口：

- `.agents/skills/nba/nba_daily_auto/install_macos_launchd.sh`

Settlement 會先輸出本機 proposal；未獲明確批准前唔會自動 POST／apply 去外部 ledger。

### Current reality

**sidecar（`.market_legs.json`）係唯一機器介面**（EXP-20261104-04）：dashboard（`multisport_exporter.nba_combos`、
`nba_tracking`）、發佈防火牆同 `generate_nba_sgm_reports.py` 只讀 sidecar，而且要 `report_sha256` 對得上報告先信。
組合標題喺 sidecar 嘅 `heading`；舊引擎（11-04 之前）冇呢欄，用 `NBA_LEGACY_TITLES`。舊 sidecar 冇存 CoV，所以歷史腿嘅
`coefficient_of_variation` 係 null。Reflector（`verify_props_hits.bound_sidecar`、`nba_reflector_orchestrator.sidecar_rows`）
亦只讀 sidecar（EXP-20261104-06），所以 **`report.py` 嘅 Markdown 而家係純顯示，冇嘢 parse 佢**。舊 Markdown 先有嘅
L10 次數／avg／med／SD／CoV 標籤，喺 reflector 行係 None。extractor／orchestrator 已剷死 code（EXP-20261104-07）：
`nba_game_data` 唔再有 `odds`／`news`／`splits`／`h2h`／`prop_analytics`／`fatigue`，extractor 一定要 `--game`，orchestrator
冇 `--legacy`／`--debug-skip-extractor`／`[FILL]` 流程。scheduler 未重寫。

## tennis-wong-choi

2026-11-06 全面重建（`docs/plans/2026-11-06-tennis-rebuild-log.md`）。結構、命令、排程睇
[README](../../tennis-wong-choi/README.md)。要記住嘅幾點：

- 排程入口：`tennis-wong-choi/scripts/tennis_daily_schedule.py`（`--night`、`--refresh-today`、預設 18:00）；
  每日流程喺 `src/tennis_wc/run.py`。
- **一本帳**：`prop_tracker`（每個定價 prop）＋`featured_picks`（精選，第一次出嘅價凍結）＋
  `prop_live_bets`（Kelvin 人手記嘅實盤）。`clv_tracker`／`combo_tracker`／`market_predictions` 只係歷史，唔再寫。
- 只為 7 個 family 定價；Aces／雙誤／盤數波膽暫停，全場總局數唔定價（`pricing/props.py` docstring）。
- **改定價 code 要過重播**：`docs/experiments/patches/tennis_rebuild/replay.py` 喺凍結 DB 上比對每一行
  `prop_tracker`（包括凍結證據），容差 1e-9。重播唔一樣就係改咗模型，要行 `model-regression-gate`。
- **歷史重播要剔走「同一場」**：`player_match_history` 嘅日期有時早過賽程日（來源用賽事開始日），直接用「日期早過今場」會食咗自己賽果。
  一定要剔走同一對球員喺賽程日 −13 至 +1 日內嘅往績，並且唔准退用 `players.overall_elo`（係現時值）。2026 年舊賽程未清走之前，歷史判斷只用 2021–2025 研究表。
- **用舊賠率做研究一律經 `tennis_wc.select.clean_price.clean_prematch_prices`**：只取第一個賽前快照，用原始頁面核對 A/B 方向
  同開波時間，走地價、賽果衝突、身份唔符、方向調轉（2026-10-09 或之前有 79 行）全部剔走並報原因。唔好自己寫 `MIN(id)`。
- 未證實賺錢：唔落真錢，`store/live_bets.py` 只收精選、每注最多 0.5 單位。

## HKJC / AU Reflectors

### HKJC Reflector main entry

- `.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_reflector_orchestrator.py`

### AU Reflector main entry

- `.agents/skills/au_racing/au_reflector/scripts/au_reflector_orchestrator.py`

### What they do

兩條 race reflector 主線而家都有 unified orchestrator wrapper，負責：

- 賽果 extraction / results file resolve
- 單 meeting review
- report generation
- archive backtest / review phase

### Typical outputs

- meeting-level reflector report
- results summary JSON / markdown
- review / backtest summary

## Related Components

### Extractors

- `hkjc_race_extractor`
  HKJC racecard / formguide / result / starter data extraction
- `au_race_extractor`
  AU Racenet extraction

### Auto engines

- `hkjc_wong_choi_auto`
  HKJC deterministic engine、renderer、tests、weight review tools
- `au_wong_choi_auto`
  AU deterministic engine、logic builder、archive calibrator、ML diagnostics

### Reflectors

- `hkjc_reflector`
  HKJC post-race review、walk-forward backtests、results database sync
- `au_reflector`
  AU shadow tests、matrix diagnostics、archive analysis

### Dashboard

- `Horse_Racing_Dashboard/`
  收集 HKJC + AU meeting snapshot，生成 static dashboard，同 Cloudflare Pages deploy

## Important File Conventions

以下命名規則係主流程會直接依賴：

- `Race_X_Logic.json`
  逐場 deterministic intermediate
- `Race_X_Auto_Analysis.md`
  逐場最終文字分析
- `Race_X_Auto_Scoring.csv`
  逐場 feature / matrix / rank 輸出
- `HKJC_Auto_Scoring.csv`
  HKJC 全 meeting scoring summary
- `Meeting_Auto_Scoring.csv`
  AU 全 meeting scoring summary
- `* Race * Facts.md` / `*Race N Facts.md`
  facts layer，後續 logic build / enrich 會直接食

如果手動整理檔案：

- 唔好亂改 race number
- 唔好混用 `Race 1` 同 `Race_1` 去代表唔同場次
- 盡量保留 meeting folder 日期 / 場地前綴

## Legacy And Deprecated Paths

2026-10-29 已剷走 LLM 年代同 SIP 嘅死 code（約 95 個檔：LangGraph `racing_graph_*`、
`rating_engine_v2` / `grading_engine` / `compute_rating_matrix*`、`compile_analysis_template*`
嘅 `{{LLM_FILL}}` 流程、`sip_engine` / `inject_sips` / `sip_conflict_scanner`、
`preflight_environment_check`、`.agents/rules/GEMINI.md` 等）。判斷方法係由所有現役入口
（orchestrator、排程、`檢查.sh`／`健康.sh`／`保存.sh`、launchd）做 import + 腳本路徑可達性掃描，
冇一條路去到嘅先刪。要睇舊版就用 git history，或者：

- `.agents/archive/wong_choi_legacy_snapshot_20260526/`（只供比對）
- 舊版 workflow 文檔（`resources/*.md`、部分 `SKILL.md`）仲有提到 Gemini / LLM 必須參與嘅描述

注意名字有 skeleton 唔等於死 code：`create_hkjc_logic_skeleton.py`、`inject_hkjc_fact_anchors.py`
係 HKJC 主線仲用緊。SIP 已經全部剷走：最後一個 SIP-C 喺 EXP-20261116-03 剷（佢其實係檔位粗修正，
由 `hkjc_racing_engine/draw_style.py` 正式處理）。`_apply_sip_enhancements` 留做空 hook 畀 forward shadow arm 用。

## Practical Rule Of Thumb

如果你只想安全咁理解 repo：

1. `SETUP.md` 負責安裝
2. `AGENTS.md` 負責講清楚現役架構同主入口
3. `HKJC Wong Choi` / `AU Wong Choi` 以 Python orchestrator 為準
