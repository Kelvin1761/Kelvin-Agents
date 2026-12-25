### 做咗咩
只讀審閱本分支相對 `main` 嘅完整 diff，並全 repo 搜尋核對 AU 讀分／名次／機率／評分 CSV／`Logic.json` 消費者（回放、golden、shadow arm、紙上封存、精選判決、D10 監察）。**冇改任何檔，冇行測試或 git。**
---
### 一、讀分位漏改清單（重點）
#### 1. 未改而會被混合分污染（HIGH）
1. **D10 監察（`EXP-20261224-46`）及所有 AU 假設／自學登記 shadow arm**
   - 位置：[au_hypothesis_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py#L606)（連帶 [au_registered_arm.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_registered_arm.py#L244) 擬合）。
   - 失敗情境：本分支並未套用交接文件「建議 diff 一」，第 606 行仍係 `float(p["ability_score"])`。一旦開 `WC_AU_MODEL_BLEND_LIVE=1`，D10（`EXP-20261224-46`）、H2／H3／四個修正 arm（`EXP-20261201-05..08`）同自學登記 arm 會全部量緊「混合分 + 候選項」而非「純引擎 + 候選項」。
   - 嚴重度：**HIGH**。
2. **濕地好手模型殘差 forward（`wet_cohort`，`EXP-20261216-03`）**
   - 位置：[au_cohort_residual_forward.py](.agents/skills/au_racing/au_daily_auto/au_cohort_residual_forward.py#L10-L50)（讀 `reviews/au/*.json` 嘅 `today_model_expected`，來源為 [post_review.py](.agents/skills/shared_racing/scripts/post_review.py#L267-L327) → [model_probability.py](.agents/skills/shared_racing/scripts/model_probability.py#L311-L320)）。
   - 失敗情境：[2026-12-25-au-blend-live.md](docs/plans/2026-12-25-au-blend-live.md#L48) 寫「濕地好手（已判決）」，疑似誤讀 [au_forward_tracker.py](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L61-L63) 夠數後先用嘅 `action` 字串。`START = "2026-12-17"`、`TARGET_HORSES = 4107`，開混合會將混合分殘差混入呢個未完嘅預先登記測試。（註：本工作區見唔到本機 `au-wet-cohort-forward-status.json`，**未能由 code 證實**實數係咪未滿，請本機核實。）
   - 嚴重度：**HIGH**（若未滿 4,107 匹）。
3. **精選三關判決同卡面「原有獨贏／入位」（`dash-merge` 未落）**
   - 位置：`Horse_Racing_Dashboard/backend/services/featured_picks.py`（本工作區唔存在，喺 `dash-merge`）及 [static_template.html](Horse_Racing_Dashboard/static_template.html)。
   - 失敗情境：本分支只喺 [model_prob_display.py](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L105-L112) 補咗 `engine_win`/`engine_place`，未改精選判決同前端；若兩支合併後漏落「建議 diff 二」，澳洲精選會拿混合首選對封存純引擎首選而誤報 `changed`，卡面「原有」會顯示混合機率。
   - 另檢視交接文件「建議 diff 二」（[2026-12-25-au-blend-live.md](docs/plans/2026-12-25-au-blend-live.md#L124-L136)）：`_au_engine_score` 直接 `from engine_score import engine_score` 而冇似 [model_prob_display.py](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L62) 先補 `shared_racing/scripts` 入 `sys.path`（**未能由本工作區證實** `dash-merge` 嘅 `featured_picks.py` 有冇預先加路徑，落地前必查）；且若 `score_overlays` 缺失會靜靜退返讀混合後 `ability_score`。
   - 嚴重度：**HIGH**（開開關前必落）。
#### 2. 會夾雜新舊兩段／漂移校準（MEDIUM）
4. **自學 L3 假設驗證 ＋ 季度篩選（交接文件漏列 `quarterly_screen.py`）**
   - 位置：[hypothesis_judge.py](.agents/skills/shared_wong_choi/hypothesis_judge.py#L87-L90)、[quarterly_screen.py](.agents/skills/shared_wong_choi/quarterly_screen.py#L272)。
   - 失敗情境：經 `model_probability.collect` → `walk_forward` 讀已發佈分，開混合後 watching 中嘅舊假設同季度篩選會跨兩個模型。
   - 嚴重度：**MEDIUM**。
5. **機率校準係數混用 ＋ 精選「原有」機率被拉平**
   - 位置：[model_probability.py](.agents/skills/shared_racing/scripts/model_probability.py#L224-L239)、[model_probability.py](.agents/skills/shared_racing/scripts/model_probability.py#L311-L320)、[calibration_board.py](.agents/skills/shared_racing/scripts/calibration_board.py#L239-L250)、[model_prob_display.py](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L106-L111)。
   - 失敗情境：`model_id("au")` 同 `au_model_epoch()` 只盯 `scoring_golden.json`，開混合後唔會變。每晚 `--refit au` 會用「舊日純引擎＋新日混合分」一齊 fit `AU_Prob_Calibration.json`（混合分分佈闊過純引擎分，斜率 `beta_win`/`alpha` 會向下漂移），而 `model_prob_display.py:108` 再用同一套 `params` 套落純引擎分計 `engine_win`/`engine_place`，令精選卡「原有」勝率系統性偏平。
   - 嚴重度：**MEDIUM**。
6. **Sportsbet vs Betfair 頭兩選紙上位注 forward（`EXP-20261121-31`）**
   - 位置：[au_sb_betfair_forward.py](.agents/skills/au_racing/au_daily_auto/au_sb_betfair_forward.py#L112)（經 `au_betting.top_two` 讀已發佈報告頭兩選）。
   - 失敗情境：測試中途由純引擎頭兩選換成混合頭兩選；開開關前要決定改讀純引擎抑或分段凍結。
   - 嚴重度：**MEDIUM**。
7. **離線回放／研究腳本（補列交接文件漏提嘅 3 處）**
   - 交接文件已列 `au_window_review`、`au_dump_sb_leaves`、`au_archive_calibrator` 等；另外以下 3 處亦會讀到混合後分數（皆未改，屬**LOW**離線研究工具）：
     - [au_ml_dataset.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_ml_dataset.py#L542)（經 `au_archive_calibrator` 讀 `champion_score`）
     - [au_target_gap_report.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_target_gap_report.py#L101)（經 `au_archive_calibrator.iter_logic_rows` 讀 `model_score`）
     - [au_leaf_power.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_leaf_power.py#L128)（凡 `_score` 結尾全掃，包含 `ability_score`/`final_rank_score`）
#### 3. 核實已正確讀純引擎分（冇漏）
- **紙上封存**：[au_tabicl_paper.py](.agents/skills/au_racing/au_daily_auto/au_tabicl_paper.py#L383)（[au_tabicl_features.py](.agents/skills/au_racing/au_daily_auto/au_tabicl_features.py#L42-L129) 唔讀 `rank`/`grade`）、[au_benter_stage2.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_stage2.py#L711) 與 [L896](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_stage2.py#L896)、[au_benter_preview.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_preview.py#L37) 與 [L217](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_preview.py#L217)、[au_exotic_probability.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_exotic_probability.py#L158)（當場經 `stage2.compute_stage2` 亦扣返了）。[leader_paper.py](.agents/skills/shared_racing/scripts/leader_paper.py#L194) 目前只有 HKJC 封存路徑。
- **Golden**：[golden_scoring.py](.agents/skills/shared_racing/scripts/golden_scoring.py#L196-L248) 只讀 `feature_scores` 重算；但 `scoring_constants.json` 本分支故意未更新，合併前未跑 `--record-constants` 會令 `./檢查.sh` 紅。
- **其他前向／訓練表**：[au_lpos_live_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_lpos_live_forward.py#L63)、[au_h1_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_h1_forward.py#L200)、[au_fit_calibration_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_fit_calibration_forward.py#L107)、[au_trainer_residual_table.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_trainer_residual_table.py#L65-L71)（連帶 `au_residual_shadow.py`）、`au_speed_venue_audit.py`（連帶 `au_speed_shadow_monitor.py`）、`au_speed_recency_shadow.py`、`au_sectional_audit.py`、`au_feature_ab.py`、11 個 `exact_score` forward 同 [au_s2_forward_shadow_20261016.py](scratch/au_s2_forward_shadow_20261016.py) 全部核實冇食混合分。
---
### 二、本 diff 嘅程式／競態／合約／吞錯問題
1. **早更重評被早場卡死 ＋ 非雲端錯觸發 `cloud_down` ＋ 失敗後仍用舊 `Model_Blend.json` 重評（HIGH）**
   - 位置：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4877-L4885)、[au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L31-L49) 及 [L91-L95](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L91-L95)。
   - 具體失敗情境：
     1. 早更 `refresh_one_meeting` 只重評尾場（例：R6，3 小時後開跑），但 `step_model_blend` 冇傳 `todo` 給 `au_model_blend_live.py`，後者 prepare 全場所有未開跑場次並檢查 `min(start_utc) - 30min`。只要 R1 仲有 15 分鐘開跑（或跑 Colab 途中 R1 開跑），成個場次即拋 `ValueError`（`rc=1`），R6–R8 冇得混。
     2. 任何 `rc != 0`（包括上述本地「太近開跑」）都會令 `book["cloud_fails"] += 1`。早更兩個東岸場近開跑就會達到 `BLEND_MAX_CLOUD_FAILS = 2`，之後所有仲有幾粒鐘先跑嘅西澳／南澳場次全被 `cloud_down` 跳過，從未問過 Colab。
     3. `rc != 0` 後第 4884 行只檢查 `(folder / Model_Blend.json).is_file()` 而唔 return；早更時昨晚舊檔仍存在，結果違反 `au_model_blend_live.py:4`（「成功先帶 `WC_AU_MODEL_BLEND=1` 逐場重評」），照跑整圈重評兼覆寫 `applied: False` 入原檔；若某場只有非指紋特徵改變而引擎分湊巧喺 `3e-4` 內，更會錯套舊預測（因 [model_blend.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/model_blend.py#L78-L101) 唔核 `input_sha256`）。
2. **撤回監察 `MIN_DAYS` 永久死鎖 ＋ 提早消耗唯一一次 Telegram 通知（HIGH）**
   - 位置：[au_model_blend_forward.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_forward.py#L145-L156)、[au_forward_tracker.py](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L109-L111) 及 [L372-L382](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L372-L382)。
   - 具體失敗情境：
     1. 第 145 行先截 `cohort = good[:TARGET_RACES]` 再計 `days = len({r["date"] for r in cohort})`。一旦頭 1,000 場橫跨少於 10 個賽日（起點正值 Boxing Day／新年大賽期），之後就算多幾十個賽日，`good[:1000]` 永遠係同一批 1,000 場，`days` 永遠 `< 10`，**永久死鎖判唔到**。
     2. `FORWARD_TESTS` 登記 `model_blend_live` 冇設 `ready_from_status=True`（狀態檔亦冇寫 `ready`）。當 `races_collected >= 1000` 而 `days < 10`，`tracker.progress()` 會判 `ready=True`（但 `done=False`、冇 `evaluation`），`check()` 即刻發掉唯一一次 Telegram 並鎖入 `notified`，真正凍結判決時反而唔會再通知。
3. **單場缺排位資料令 `_is_current` 永遠 `False`，反覆重跑 Colab（MEDIUM）**
   - 位置：[au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L42-L46) 及 [L61-L71](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L61-L71)。
   - 具體失敗情境：`build()` 遇任何一場缺騎／練／檔／磅會 `continue` 唔寫入 `old["races"]`；下次 `_is_current()` 對 `manifest["races"]` 每場直查 `old["races"][str(i["race_no"])]` 必拋 `KeyError` → 吞錯回 `False` → 每次重交 Colab。
4. **混合後負分令 `parser_au.py` 解析失敗，整場 dashboard 冇分／冇勝率／冇組合預覽（MEDIUM）**
   - 位置：[au_racing_engine/model_blend.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/model_blend.py#L57-L68)、[au_auto_orchestrator.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_auto_orchestrator.py#L143-L150)、[parser_au.py](Horse_Racing_Dashboard/backend/services/parser_au.py#L393-L395)。
   - 具體失敗情境：公式 `10·b/engine_weight ≈ 8.54`，極端大冷門 `p_win` 貼近 `CLIP = 1e-4`（`logit = -9.21`）時 `delta` 可達 `-38` 以上，低分馬 `ability_score` 會變負數（例如 6 匹場 5 匹 `p≈0.2`、1 匹 `ability=38, p=1e-4` → `final ≈ -0.6`）。`au_auto_orchestrator.py:150` 嘅 regex 已容許負號 `[-\d.]+`，但 `parser_au.py:393` `AU_SCORELINE_RE` 係 `([\d.]+)`，解析出 `ability_score=None, rank=None`，導致整場 `model_prob_display.attach` 回 0、`ticket_display` 失 `leader_gap`/`ticket_preview`、`au_race_versions._check_projection` 失敗。
5. **`_blend_meeting` 異常回滾冇檢查場次係咪已開跑（MEDIUM）**
   - 位置：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4915-L4920)。
   - 具體失敗情境：早更若 R1 提交完後開跑，跟住 R2 或 `_merge_meeting_scoring_csv` 拋例外，`except BaseException:` 無條件把 `backup` `os.replace` 覆寫已開跑嘅 R1 檔案，違反 AU 排程「已開跑場次一個 byte 都唔會改」合約。
6. **`model_prob_display` 壞 `model_blend_delta` 被吞，靜靜用混合機率冒充「原有」（MEDIUM）**
   - 位置：[model_prob_display.py](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L66-L81) 及 [L95-L111](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L95-L111)。
   - 具體失敗情境：若 CSV 嘅 `model_blend_delta` 係非法字串／`nan`，`_abilities(..., engine=True)` 捕到 `ValueError` 回 `{}`，`set(engine) == set(ab)` 變 `False`，於是唔附 `engine_win`/`engine_place`；前端 fallback `shown?.engine_win == null ? shown : ...` 會靜靜把混合機率顯示成「原有」。
7. **低嚴重度防禦缺口（LOW）**
   - [au_fit_calibration_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_fit_calibration_forward.py#L107) 先行 `engine_races(races)` 先做 `ability` 非空／有限值檢查，壞 `ability` 連 `model_blend_delta` 會直接拋例外而唔係計入 `invalid_ability_races`。
   - [unified_reflector_core.py](.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py#L725) 若 `model_blend_delta` 欄有壞值（如 `"nan"`/`"abc"`），`_to_float` 回 `None`，[engine_score.py](.agents/skills/shared_racing/scripts/engine_score.py#L14) 見 `None` 會靜靜回混合分。
---
### 三、測試證明唔到佢聲稱嘅嘢
1. [test_engine_score_readers.py](.agents/skills/au_racing/au_wong_choi_auto/tests/test_engine_score_readers.py#L108-L131)：12 個讀者入面有 10 個只做原始碼字串檢查（唔係行為測試），`au_benter_stage2.py` 冇核 `engine_races`，亦冇包 `au_hypothesis_forward.py`、`au_cohort_residual_forward.py`、`hypothesis_judge.py`、`quarterly_screen.py`、`au_sb_betfair_forward.py`。
2. [test_au_model_blend_forward.py](.agents/skills/au_racing/au_daily_auto/tests/test_au_model_blend_forward.py#L65-L103)：`test_needs_enough_days` 冇喺補加新賽日後重跑（漏測永久死鎖）；`test_tracker_registers_and_reports` 只測 `count=12`，漏測 `count=1000, race_days=5` 令 tracker 提早 `ready=True`。
3. [test_au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/tests/test_au_model_blend_live.py#L80-L334)：只用單場卡，冇測單場缺排位導致 `_is_current` 失效、早場近跳閘卡死尾場、舊 `Model_Blend.json` 殘留遇 `rc!=0` 照跑重評，以及負分報告解析；排程次序只用源碼 `str.index`。
---
### 四、未確定／需總指揮判斷
- `EXP-20261216-03`（`wet_cohort`）本機真實狀態檔喺 workspace 外，未能確認目前是否已夠 4,107 匹凍結；若未夠，開混合前必須改用純引擎機率或先決定點處理。
- `dash-merge` 分支嘅 `featured_picks.py` 唔喺本工作區，未能核實「建議 diff 二」導入 `engine_score` 嘅 `sys.path`。
- `au_sb_betfair_forward.py`、`hypothesis_judge.py`／`quarterly_screen.py`、`AU_Prob_Calibration.json` 要由總指揮拍板開混合前點切分（改扣返純引擎分定另起 `model_id`/epoch）。
- 合併前本機要補跑 `golden_scoring.py --platform au --record-constants`。
FIX
