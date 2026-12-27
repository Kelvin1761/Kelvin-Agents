# 2026-12-28 香港舊賽日重評：逐日統計定現有統計（審計＋修正）

## 先講機制（同原本講法有少少出入）

`live_priors.temporal_source_is_safe`（`hkjc_wong_choi_auto/scripts/hkjc_racing_engine/live_priors.py:103-146`）分兩條路：

| 賽日相對香港今日 | 規則 | 行號 |
|---|---|---|
| 賽日 **≥ 今日**（live／同日重評） | 現有統計照用；**除非** `stats_meta.json` 嘅 `latest_result_date ≥ 賽日`（即已含當日賽果）→ 中性；`WC_HKJC_LIVE_CARD=1` 就報錯 | 120-142 |
| 賽日 **< 今日**（舊賽日） | 一定要 `temporal_mode == "point_in_time"` 而且 `as_of_date == 賽日`，否則中性。**同 stats_meta 無關** | 143-146 |

所以：

- 用「現有統計」重評**真正舊賽日**（< 今日）嘅工具，自 EXP-20261015-02（10 月中）起已經係騎練分全部中性，唔係 12-27 先開始。12-27 加 `stats_meta.json` 冇令佢哋更差，亦冇令佢哋變好。
- 12-27 嘅 stats_meta 新增影響嘅係：(a) **同日賽後重評**（賽日 = 香港今日，統計已重建到當晚）；(b) 任何**將 `hk_today` 改做賽日**嚟假裝 live 嘅工具（全 repo 只有 `tests/golden/raw_golden.py:57`）。
- 「首選 316 場郁 61 場」呢個數我冇得喺呢度重現（冇 shell、冇跑數），唔確認係邊條路造成。
- 防護本身冇改（冇放寬）。`test_historical_stats_guard.py::test_guard_itself_unchanged` 鎖住。

「逐日統計」= `pit_backtest.inject_as_of(rows, 賽日)`：只用賽日之前嘅賽果重建騎練評分（`live_priors._JT_RATINGS`）同騎練組合／同程／換騎先驗（`engine_core._TRAINER_SIGNAL_PRIORS`），兩個都標 `point_in_time`。

## 入口逐個睇

路徑前綴：`R` = `.agents/skills/hkjc_racing/hkjc_reflector/scripts/`，`A` = `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/`，`S` = `.agents/skills/shared_wong_choi/`。行號係改完之後嘅。

### 正式工具

| 入口 | 用緊 | 中唔中招 | 行號 | 處理 |
|---|---|---|---|---|
| `R/rescore_backtest.py` CLI `main` | **以前用現有統計** | **中**：舊賽日騎練分全部中性；同日重評亦中性 | 266-300（改前 269-278） | **已改**：每個賽日先 `inject_as_of` 再評；逐日統計載入失敗、資料夾冇日期 → `SystemExit` |
| `R/rescore_backtest.py` `rescore_meeting`／`rescore_logic`（函數） | 用 caller 注入咗乜就乜 | 視乎 caller | 176、132 | 冇改（共用函數；caller 負責注入，見下面 patches） |
| `R/pit_backtest.py` `main` | 逐日（`load_all_rows`，基準季度範圍） | 唔中 | 300、312-313 | 加 `require_point_in_time_priors` 核對 |
| `R/hkjc_eval_harness.py run`（預設，forward 重核亦用） | 逐日（`pit_backtest.load_all_rows`，基準季度範圍；歷史回放由 `hkjc_history_replay_eval` 換 loader） | 唔中 | 166-181 | 注入後加核對（arm 包錯 `inject_as_of` 都會停）；失敗訊息以「賽日 <資料夾> 停低」開頭 |
| `R/hkjc_eval_harness.py run --no-pit` | **現有統計** | **中**（help 寫「有 lookahead」，其實係騎練全中性） | 146-148、377 | **已改**：`--no-pit` 直接 `SystemExit`，唔再行 |
| `R/hkjc_history_replay_eval.py` | 逐日（`load_all_rows_extended`，經 harness） | 唔中 | 22、60 | 經 harness 自動受新核對保護 |
| `R/hkjc_history_replay_prun.py` | 逐日（每季開 subprocess 跑 `hkjc_history_replay_eval.py run`） | 唔中；但 2019/20 第一個賽日（2019-09-01）之前冇任何賽果，零行拒絕會令該季失敗，而任何一季失敗就唔合併 | 18-21、46-50 | **已改**：2019/20 只當暖機（照樣係後面季度嘅賽前資料），唔評分，由 2020/21 起評；失敗訊息列明季度，harness 訊息列明賽日 |
| `R/hkjc_history_replay_pit.py` | 只係提供逐日 rows（舊季唯一擴展來源） | 唔評分 | 51 | 冇改 |
| `R/hkjc_history_replay_profile.py` | 馬匹往績改讀存檔 | 唔評騎練 | 89-116 | 冇改 |
| `R/hkjc_history_replay_run.py` | 只行 inject Facts＋skeleton 生成 Logic，唔行評分引擎 | 唔中 | 143-179 | 冇改 |
| `R/hkjc_history_replay_build.py`、`hkjc_history_replay_fidelity.py` | 建索引／比 dump | 唔評分 | 307、66 | 冇改 |
| `.agents/scripts/colab_replay.py` 打包 `pack_hkjc` | 冇包 master stats／`stats_meta.json`（comprehensive_stats 只包 `rail_draw_results.csv`） | 唔中 | 1033-1156（1113） | 冇改 |
| `.agents/scripts/colab_replay.py` Colab runner | 逐日（`old_season_rows(HOLDOUT_START)` 換入 `pit_backtest.load_all_rows`，經 harness） | 唔中 | 1317-1347 | 經 harness 自動受新核對保護 |
| `R/review_auto_weighting.py` `run_review` | **以前用現有統計** | **中**：`current_live` 同所有候選模型嘅騎練分全中性 | 2028-2051、2182-2183、2221 | **已改**：每個賽日注入逐日統計＋核對；載入失敗 → `PointInTimePriorsMissing`；完咗還原原本來源（避免同 process 之後評 live 場食咗舊 PIT） |
| ↳ 每週覆盤 `hkjc_daily_auto/hkjc_daily_schedule.py` | 經 `run_review` | 以前中 | 3041 | 跟 `run_review` 修好；載入失敗會走現有「weekly review 失敗」通知 |
| ↳ `R/hkjc_no_regression_gate.py` `run_gate` | 經 `run_review` | 以前中 | 116 | 跟 `run_review` 修好 |
| ↳ `shared_racing/race_reflector/scripts/unified_reflector_core.py` `_legacy_run_hkjc_backtests` | 經 `run_review` | 以前中 | 1350 | 跟 `run_review` 修好 |
| ↳ `R/hkjc_pi_ablation_probe.py` | 經 `run_review`（`_features` 喺 loop 入面評，用到注入咗嘅來源） | 以前中 | 51、73 | 跟 `run_review` 修好 |
| `R/build_hkjc_ranking_dataset.py` `build_rows` | **以前用現有統計** | **中** | 665-706、777 | **已改**：同 `run_review` 一樣 |
| `A/hkjc_audit_20261226_measure.py` | 現有統計 | **中**（前後兩邊都騎練中性；量到嘅差唔含騎練互動） | 171、199-200 | **未改**：一次性審計腳本，見「未做」 |
| `S/hkjc_registered_arm.py` | 只用 `_days_since_last` | 唔讀騎練 | 60 | 冇改 |
| `S/quarterly_screen.py` | 讀封存 rows（`judge.racing_rows`） | 唔重評 | 263-275 | 冇改 |
| `shared_racing/scripts/miss_autopsy.py` | 讀存檔 Logic 分數 | 唔重評 | 337、452 | 冇改 |
| `S/dimension_check.py` | 讀 harness `--dump-matrix` dump | 唔重評；跟 dump 來源（prun = 逐日） | 218-227 | 冇改 |
| `S/dimension_daily.py`、`dimension_deep_remote.py`、`dimension_deep_au/nba/tennis.py` | 讀預製 `hkjc.*.csv.gz` 表 | 唔重評 | 50-56、190-196 | 冇改 |
| `shared_racing/race_reflector/scripts/dimension_attribution.py` | 讀 Logic／ledger | 唔重評 | 41、127 | 冇改 |
| `A/../tests/golden/raw_golden.py` | 細版資料根；`hk_today` 改做賽日（行 live 路） | **潛在**：而家輸入檔如果冇 `stats_meta.json` 就唔中；將來 `--capture` 如果包埋 `stats_meta.json`（最後賽果日 ≥ 樣本最遲 12-16），全部騎練會變中性，golden 會靜靜變 | 57 | golden 唔改（按指示）；`--capture`／`--record` 前要留意 |
| `.agents/scripts/build_comprehensive_stats.py` | 寫 `stats_meta.json` | — | 590-601 | 冇改 |

### Experiment patches（只列，唔改）

| 用緊 | 檔案（行號） |
|---|---|
| 逐日（先 `inject_as_of` 再評） | `hkjc_bitidentical.py:18-19`、`hkjc_build_runner_ds.py:35-46`、`hkjc_combo_ab.py:125-126,154`、`hkjc_combo_budget.py:34-35`、`hkjc_course_style_ab.py:349-350`、`hkjc_redundancy.py:50-52,85-86`、`hkjc_season_aware_priors_ab.py:119-120`、`hkjc_venue_ab.py:101-103`、`hkjc_trainer_recency_ab.py:275`（131 換嘅都係 PIT 版）、`hkjc_component_dump.py:33`、`hkjc_arm_recent_distance.py:21-34`（包住原版 inject） |
| 逐日（經 harness 跑嘅 arm） | `hkjc_arm_*_shadow.py`、`hkjc_arm_fig_*`、`hkjc_arm_std_pace_*`、`hkjc_arm_l400_*`、`hkjc_arm_sectional_*`、`hkjc_arm_hist_sectional.py` 等 |
| **現有統計 → 中招**（冇 inject，舊賽日騎練中性） | `hkjc_rebuild/replay.py:64`（`--no-pit` 選項）、`hkjc_race_shape_engine_arms.py:73,85,91`、`hkjc_surface_shape_ml.py:199`、`hkjc_full_history_distance_ab.py:164`、`hkjc_distance_component_ab.py:272-275`、`hkjc_awt_source_trace.py:172`；`docs/audits/hkjc-formula-review-20261019/fullout.py:22`；`docs/audits/hkjc-season-opening-20260910/run_audit.py:37`（`RacingEngine(h,{})` 冇賽日 → 中性；同檔 102-109 有 inject） |
| 只讀 harness 輸出 | `hkjc_cleanroom_logit.py`、`hkjc_overlay_walk_forward.py`、`hkjc_awt_aptitude_pit_rebuild.py`、`hkjc_label_signal_check.py`、`hkjc_weight_history_screen.py`、`hkjc_well_in_screen.py`、`hkjc_top_weight_dummy.py` 等 |

`scratch/hkjc_*_2026090*.py` 係更舊嘅草稿，冇逐個睇。

## 改動

- `pit_backtest.py`：新增 `PointInTimePriorsMissing`、`require_point_in_time_priors(賽日)`（兩個騎練來源都要係嗰日嘅 `point_in_time`，而且騎師及練馬師評分表不能為空，否則報錯）、`preserved_priors()`（還原 process 入面原本嘅來源）。
- `inject_as_of`：賽日之前零行、或者騎師／練馬師評分表為空 → `PointInTimePriorsMissing`（訊息有賽日），唔會注入半空來源。
- 上面標「已改」嘅入口全部改用逐日統計＋核對；逐日統計攞唔到就停低，唔會靜靜退中性。
- **統計範圍**：所有一般入口（`pit_backtest.main`、`rescore_backtest`、`hkjc_eval_harness` 一般路徑及經佢嘅 forward 重核、`run_review`、`build_rows`）都用 `pit_backtest.load_all_rows`，即基準嘅統計季度（`bcs.SEASONS`）。已有足夠統計時，分數同基準一致。舊季（2019–2024）賽果只經 `hkjc_history_replay_pit.load_all_rows_extended` 入（`hkjc_history_replay_eval` 換 loader、Colab runner 換 dev rows）。上一輪曾經將舊季接入所有入口，會改變組合／同程／換騎先驗（騎練主評分有季齡權重，但呢三樣用晒全部年份），已撤回。
- 一般入口重評統計季度之前嘅舊賽日 → 賽前零行 → 大聲停低（唔會自動攞舊季補）；要評舊季就用歷史回放工具。
- `pit_backtest._season_tag` 改為 `pit_sources.season_tag` 嘅別名（單一定義，行為相同）。
- `live_priors.py` 冇改；評分、常數、golden 冇改。
- 附帶影響：`pit_backtest.py`、`rescore_backtest.py`、`hkjc_eval_harness.py` 喺 `engine_fingerprint.SCORING` 入面，所以引擎指紋會變。舊 baseline 比較時會出「基準引擎同正式版唔同」提示；有足夠統計嘅 PIT 路徑計法冇變，但要嚴格就重跑 baseline。
- `review_auto_weighting` 每週覆盤而家要載入逐日統計（`pit_backtest.load_all_rows`），會慢啲；結果會同以前唔同（以前騎練全中性），係預期之內。

## 測試

`.agents/skills/hkjc_racing/hkjc_reflector/tests/test_historical_stats_guard.py`（入口測試部分使用 mock，並非完整引擎端到端測試）：

- 現有統計／冇來源／日子唔啱／得一邊注入 → 報錯；啱日注入 → 過；`preserved_priors` 出錯都還原；`live_priors` 防護冇放寬。
- `rescore_backtest` CLI：每個賽日評分時兩個來源都係嗰日 PIT；逐日統計載入失敗、資料夾冇日期 → `SystemExit`。
- harness：`--no-pit` → `SystemExit(NO_PIT_REFUSED)`；`inject_as_of` 冇生效 → `PointInTimePriorsMissing`（訊息有賽日）；一般路徑用 `load_all_rows` 原樣 rows、唔讀舊季；換成擴展 loader 先有舊季。
- 已有足夠統計時，`rescore_backtest`／`pit_backtest` CLI 注入嘅騎練評分及三種先驗同直接 `inject_as_of(load_all_rows 結果)` 完全相同。
- `run_review`、`build_rows`：模擬入口注入 PIT 後中斷，核對還原；載入失敗 → 報錯。
- 空白賽前資料或空白騎練評分報錯；一般 rows 評統計季度前嘅舊賽日報錯並列明日子；擴展 loader 可評舊季賽日；`prun` 由 2020/21 起評；`_season_tag` 係 `pit_sources.season_tag`。
- 測試喺 monkeypatch 之前 import `hkjc_history_replay_pit`，並用 monkeypatch 改 `_ORIGINAL_LOAD_ALL_ROWS`，唔會污染；有測試鎖住佢係真 `pit_backtest.load_all_rows`。

建議跑：

```
python3 -m pytest .agents/skills/hkjc_racing/hkjc_reflector/tests/test_historical_stats_guard.py \
  .agents/skills/hkjc_racing/hkjc_reflector/tests/test_pit_replay_contract.py \
  .agents/skills/hkjc_racing/hkjc_reflector/tests/test_hkjc_eval_harness.py \
  .agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/test_jt_prior_as_of_guard.py -q
```

## 未做

1. `A/hkjc_audit_20261226_measure.py`：一次性審計腳本，有 50 秒時限，載入逐日統計可能爆時限，冇改。佢 12-26 嘅結果入面，同騎練有關嘅差值都係喺騎練中性嘅情況下量。
2. 上面列為中招嘅 experiment patches 冇改；嗰啲實驗舊結果入面，騎練分係中性嘅。
3. 「316 場郁 61 場」冇重現；raw_golden 輸入檔有冇 `stats_meta.json` 未睇（係 xz 壓縮檔）。
4. 覆核丙組（原任務未完成）：
   - `R/train_hkjc_7d_ml_weights.py:549-602、647-651` 直接重評，繞過 `run_review()`，冇注入逐日統計。
   - `R/hkjc_orchestrator.py:309-317、416-443` → `A/hkjc_auto_orchestrator.py:1375-1398、1444-1450` 直接重評舊 meeting，仍會退後備值並寫回輸出。
   - `incident_reliability_ab.py:250-268` 未列入上表；`A/hkjc_audit_20261226_measure.py`（見第 1 點）一次性工具例外由總指揮判斷。
5. 覆核乙組（原有、超出範圍）：
   - `R/review_auto_weighting.py:284-417、2094-2098` 候選騎練調整（`TrainerSignalPriors`）直接合併完整季度，有前視風險。
   - `R/build_hkjc_ranking_dataset.py:337-362、413-444、845-859` 固定季度 `prior_*` 欄（`HistoricalPriors`）有前視風險。
   - `R/hkjc_history_replay_pit.py:28-35` 讀檔失敗或 JSON 損壞會跳過；非空檢查識別唔到部分缺日。
