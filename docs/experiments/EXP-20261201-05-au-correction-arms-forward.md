# EXP-20261201-05…08 AU 四個自學假設「修正 arm」：預先登記 forward（shadow）測試

> **2026-12-01 Sol 覆核後修訂（已全部處理，判決重新啟用，經家族 Holm）**
> 1. 補算只讀**快照內封存嘅 Formguide**（賽日明傳；冇封存 = 缺值）。2. `fit_frozen.py` 拒絕 `--until ≥ START`；四個假設 `born` 全部係 2026-11-27（讀 `learning/hypotheses.jsonl`），
> 截止日 = born − 1 日 = **2026-11-26**（登記值不變；Sol 話 05–07 包含 born 當日，實際 born 係 11-27、11-26 唔包）。3. 用新補算**重 fit 四個 arm**：05／06／07 frozen 逐字節不變（sha 同前），**08 權重 −3.7719 → −4.1177、sha 改變**（見下「2026-12-01 修訂」）。
> 4. 四個 arm 各自 power_precheck；5. 家族 Holm 預先登記（見「判決規則」）。**下面表入面 08 嘅舊數（覆蓋 4.9%／−3.77／1,977 匹）已被修訂段取代。**

- 日期：2026-12-01（Kelvin：自學循環假設帳四個 model_over／model_under 假設開 forward；Hydrogen／Opus 指示，Sonnet 實作）
- commit 基準：origin/main `d1895c29`（worktree `wt-auarms`）
- 引擎：`au_hypothesis_forward.py`（EXP-20261126-01/02 同一套）；**紙上 shadow，live 排名完全冇郁**（golden 120/120 一致）
- 性質：追市場軌（合約 m3）。就算 PASS 都只係「模型份量／形狀修正」，唔係贏市場；上唔上線係 Kelvin。

## 四個 arm（id 固定）

| arm | 假設（帳） | term（一個 ind） | 定義來源（同標籤／覆盤一份 code） | frozen w（ability 分） | sha256 |
|---|---|---|---|---|---|
| EXP-20261201-05 | H-au-2026-11-26-1 同場未上過名 model_over | `venue_poor ≥ 1` | `tags.is_venue_poor` ← 標籤「同場未上過名」 | −1.8244 | 0cd1ec08… |
| EXP-20261201-06 | H-au-2026-11-26-2 休後第三仗 model_under | `prep_runs == 2` | `preparation_cycle().completed_prep_runs`（label「休後第三仗」） | +2.2775 | c0086080… |
| EXP-20261201-07 | H-au-2026-11-26-3 隔 36–89 日 model_over | `days_bin(days_since_last) == "隔 36–89 日"` | `shared_racing/scripts/cohort_defs.days_bin`（覆盤 `post_review._days_bin` 而家 delegate 佢） | −0.4075 | 3d4912cb… |
| EXP-20261201-08 | H-au-2026-11-27-1 大幅縮程 model_over | `trip_cut ≥ 1` | `stability.trip_change`／`trip_change_from_runs`（入分 −5、標籤「大幅縮程」同一個函數） | −4.1177（2026-12-01 重 fit；舊 −3.7719） | 83300b01…（舊 4fe28139…） |

方向同假設一致（高估 → 負、低估 → 正）。候選 ability = live ability + w·1[組別]；冇值 = 唔喺組別。

## 點解唔讀 `tags`（舊快照冇）——欄位一律由原始欄位推導
`python_auto.tags` 只喺 2026-11 起嘅快照先有（944/1,601 匹）。所以 arm 唔讀 tags，改由快照 `Race_N_Logic.json` 嘅原始欄位，
叫**同一個引擎函數**推導（一樣嘢只准一個標準）：
- `venue_poor`：`_data.track_stats_line` ＋ `race_analysis.track_profile/meeting_intelligence.venue` → `tags.venue_poor_from_raw`（由 `_track_tags` 抽出嘅純函數 `is_venue_poor`，標籤同 arm 共用）。
- `trip_cut`：`race_analysis.distance` ＋ `_data.form_quality_runs[0].distance` → `stability.trip_change_from_runs`（`engine_core._trip_change_adjustment` 已改為叫佢；`distance_m` 亦共用）。
  **`form_quality_runs` 喺 ≈2026-10 中之前冇落盤**（引擎賽前由 Formguide 即場重算）：歷史快照由 `load_logic_fields(..., meeting_dir)` 喺記憶體叫引擎自己嘅 `data_prep.refresh_form_quality` 補（只補冇存嗰啲馬；只用 date < 賽日往績）。
  驗證：2026-11-29 三個場次（各 2 場）48 匹，補算同落盤嘅上仗路程逐匹一致。live 新快照已存，唔會觸發補算。
- `prep_runs`：`python_auto.preparation_cycle.completed_prep_runs`（引擎 `preparation_cycle` 輸出；2 ⇔ 標籤「休後第三仗」）。
- `days_since_last`：`python_auto.preparation_cycle.days_since_last_run`，分段經 `cohort_defs.days_bin`。

### 覆蓋率（2026-08-05 起 527 個有賽前快照場次、40,325 匹；`coverage_and_history.py`）
| 欄位 | 有值 % | 組別匹數 | 同引擎標籤一致（有 tags 嘅快照） |
|---|---|---|---|
| venue_poor | 100.0 | 3,128（7.8%） | 8,646／8,646 = 100% |
| prep_runs | 70.9（`preparation_cycle` 有往績 95.8%；None = 冇「休 >90 日」斷點，即唔係第三仗） | 4,125（10.2%） | 38,700／38,700（對 `label`）= 100% |
| days_since_last | 91.0（餘下 9% 初出／冇往績） | 2,307（5.7%） | 38,700／38,700（對 `post_review._days_bin`）= 100% |
| trip_cut | 舊 89.6／**新（快照封存）約 70.6**（見修訂 A） | 舊 1,977／新約 1,260（見修訂 B：組別覆蓋 3.85%） | 8,646／8,646 = 100%（有 tags 嘅快照；舊口徑） |

## 發現窗之前嘅歷史檢查（**只做診斷，唔用嚟揀參**）
組別「入前三實際 − 校準模型機率」殘差；模型機率 = `model_probability.walk_forward`（只用之前賽日 fit）、市場 = SP power 去水＋Harville；
按賽日 cluster bootstrap 95% CI（`post_review._boot_ci`）。窗 = 2026-08-05 → born−30 日（H-…-11-26 → 10-27；H-…-11-27 → 10-28）。

| arm | 窗內組別匹／日 | 模型殘差 pp [95% CI] | 市場殘差 pp [95% CI] | 同假設方向？ |
|---|---|---|---|---|
| 05 同場未上過名 | 1,119／38 | −1.49 [−3.73, +0.60] | +0.78 [−1.08, +2.85] | 同方向，CI 跨零（弱） |
| 06 休後第三仗 | 1,502／38 | +0.63 [−1.28, +2.64] | −1.32 [−3.33, +0.59] | 同方向，CI 跨零（弱） |
| 07 隔 36–89 日 | 902／38 | −0.13 [−3.04, +2.47] | +0.50 [−2.42, +3.11] | 發現窗外幾乎冇訊號 |
| 08 大幅縮程 | 742／39 | −5.69 [−9.24, −1.69] | −0.06 [−3.63, +3.72] | 同方向、CI 全負；市場冇偏差（模型錯、市場啱） |

讀法：只有 08 喺發現窗之外仍然顯著；05／06 同方向但未達顯著；07 發現窗外冇重現（亦即 forward 先係把尺，唔好期望太高）。
全部只係描述，唔改任何 arm 設定。

## 2026-12-01 修訂（Sol 覆核 FIX 後；結果全部喺外置碟 `scratch/auarms-20261201/`）

### A. 舊快照補算改用快照封存嘅 Formguide —— 影響幾多匹馬（只影響 trip_cut／arm 08）
比較對象：**舊**＝補算讀場次目錄 Formguide（可被覆寫）；**新**＝讀選定快照內封存嘅 Formguide（賽日明傳）。範圍 = fit 用嘅 3,426 場／33,676 匹（2026-08-05 → 11-26，有賽前快照）。
| 項目 | 匹數 |
|---|---|
| 組別（trip_cut ≥ 1）轉變 | **356 匹**：355 匹由「縮程組」跌出，1 匹新入 |
| 缺值狀態轉換 | 6,408 匹：6,397 匹有值 → 缺值、11 匹缺值 → 有值（有值匹數 30,154 → 23,768） |
| 其餘（組別唔變，包括缺值→缺值） | 33,320 匹 |
舊補算入面約 18% 縮程組馬係靠賽後可被覆寫嘅 Formguide 先歸入嘅，新規則下不再計入（寧缺勿濫）。
腳本：`scratch/auarms-20261201/cohort_diff.py`（只讀）；結果 `cohort_diff.json`。05／06／07 唔用 `form_quality_runs`，組別不變。

### B. 重 fit（`--until 2026-11-26` = 四個假設 born(2026-11-27) − 1 日；fit_frozen 已拒絕 `--until ≥ START`）
BASE `S2_LIVE.json`（sha 53a20f59…），3,426 場／32,835 匹／88 日；命令：
`fit_frozen.py --arm EXP-20261201-0N --until 2026-11-26 S2_LIVE.json EXP-20261201-0N.frozen.json`
| arm | 新 w | 舊 w | 組別覆蓋（新／舊） | frozen sha256 |
|---|---|---|---|---|
| 05 | −1.8244 | −1.8244（逐字節同） | 7.83%／7.83% | 0cd1ec08…（不變） |
| 06 | +2.2775 | +2.2775（逐字節同） | 10.13%／10.13% | c0086080…（不變） |
| 07 | −0.4075 | −0.4075（逐字節同） | 5.78%／5.78% | 3d4912cb…（不變） |
| **08** | **−4.1177** | −3.7719 | **3.85%**／4.92% | **83300b01…**（舊 4fe28139…；`ARMS` 已更新） |
08 in-sample log-loss 0.546485 → 0.546168（舊 0.546141）。fit 仍係 in-sample，唔係證據。

### C. 功效預估（`power_precheck.py --platform au S2_LIVE.json --seeds 5 --null 50`；合約 §6）
理想合成訊號（同模型無關、組別差精確 = 上限）。預期效應有兩個口徑：發現窗內（贏家詛咒，偏樂觀）同**發現窗外實測**（誠實）。**登記以發現窗外實測做準**。
| arm | 覆蓋 | 發現窗內 gap → 通過率 | 發現窗外 gap → 通過率 | 判定 |
|---|---|---|---|---|
| 05 | 7.8% | 4.7pp → 60% | 0.78pp → **0%** | **低功效** |
| 06 | 10.2% | 3.5pp → 60% | 0.63pp → **0%** | **低功效** |
| 07 | 5.7% | 5.3pp → 60% | 0.13pp → **0%** | **低功效** |
| 08 | 3.85%（重 fit；模擬用舊口徑 4.9%） | 8.4pp → 80% | 5.69pp → **3/5（60%）** | 邊緣 |
（seeds = 5，通過率只有 0／20／…／100% 解析度；08 以舊覆蓋口徑模擬，只作排名尺粗略預估，最終 Holm 加市場閘通過率未估。）Opus 決定：05／06／07 發現窗外功效 0/5 仍開，因為已預先登記、屬零成本紙上 shadow、作為家族成員受 Holm 保護，單獨唔可以支持上線；08 功效 3/5 屬邊緣，仍做，因為係家族主要假設。05／06／07 照留喺家族（m 固定 4），`LOW_POWER_ARMS` 標住，判決 JSON 帶 `low_power`；PASS 率低係預期，唔好因為冇 PASS 就當「試晒」。

## 預先登記（fit 一次、唔准重 fit）
- fit：`docs/experiments/patches/au_hyp_forward/fit_frozen.py --arm EXP-20261201-0N --until 2026-11-26 <S2_LIVE.json> EXP-20261201-0N.frozen.json`
  BASE = `au-debut-trainer-20261124/S2_LIVE.json`（現行 live 引擎含 S2 重評分；sha 53a20f59…），2026-08-05 → 11-26，**有賽前快照嘅 3,426／4,299 場、88 日**（欄位喺賽前快照抽，同 forward 一份 `load_logic_fields`）。
  形狀同 H1：logit P(top3) = a + α·(ability−場均) + γ·logit(3/N) + β·(term−場均)，w = β/α。
- in-sample log-loss（唔係證據）：05 0.546485→0.546380、06 →0.546207、07 →0.546480、08 →0.546141。
- frozen.json sha256 登記喺 `ARMS`，載入時核對；`test_forward_engine_never_refits` 攔重 fit。
- START = **2026-12-01**；目標同 EXP-20261126-02：第一次**同時**夠 **60 個賽日同 2,000 場**嗰日做 cutoff；之前快照場次只做 walk-forward 校準。唔准因結果邊緣而延長。

## 判決規則（合約 m3 追市場軌，每 arm 判一次就凍結）
排名尺 v2 PASS（只計 forward 賽日）**而且** windowed gap_change 點估計 ≤ 0；另報市場尺 A／B。判決鎖
`<資料根>/WongChoiControl/forward_verdicts/EXP-20261201-0N.json`。PASS = Kelvin 決定上唔上線；FAIL = 記錄，唔准同一批數據重試。
**家族 Holm（2026-12-01 預先登記，Sol 覆核 FIX 後；取代舊「四個 arm 各自獨立判、冇多重比較校正」）**
- 四個 arm 係同一批賽日嘅**一個家族**（`au_hypothesis_forward.CORRECTION_FAMILY`），m 固定 = 4。
- **家族主指標** = 各 arm 排名尺 v2 嘅單邊賽日 cluster bootstrap p（H0：Δlogloss ≥ 0，`p = (1+#{Δ*≥0})/(B+1)`，B = 2000；
  `au_logloss_ruler.evaluate` 新增輸出欄 `p_dlogloss_ge0_boot`，純新增、唔入 verdict）。Holm step-down，家族 α = 0.05。
- arm PASS 要**三樣同時成立**：Holm 調整後 p ≤ 0.05 ∧ 排名尺 v2 PASS（原有護欄：logloss CI 上界 < 0、AUC 護欄、beats-null）
  ∧ windowed gap_change 點估計 ≤ 0（市場差距閘）。其中市場尺 A／B 照報。
- **一次過判**：四個 arm 全部夠數（各自 60 賽日＋2,000 場 cutoff）先判，同一刻寫晒四個 arm 判決鎖＋`EXP-20261201-FAMILY.json`
  （`judge_family`）；之前冇任何一個 arm 單獨封判決（`judge_once` 對呢四個 arm 直接拒絕），所以冇可能睇完同批結果先揀一個。
  未齊 = state `waiting_family`。唔准因結果邊緣而延長／提早停（optional stopping）。
- 功效 < 50% 嘅 arm 標 `low_power`，照留喺家族（m 唔減；減 m 係事後揀），PASS 率低係預期（見下面功效表）。
- 測試：`test_holm_step_down_values`、`test_family_verdict_needs_holm_and_arm_level_guard`（四個 p = 0.03 全部 arm 層 PASS，Holm 後全 FAIL）、
  `test_judge_family_waits_then_judges_once_for_all_four`、`test_correction_arm_cannot_be_judged_alone`、`test_ruler_reports_one_sided_bootstrap_p`。
bias 判（L3／Astra 預登記 1,000 匹、≥30 賽日、2027-02-28）同 arm 嘅排名判並行，唔互相取代。

## 接駁
- `au_forward_tracker.FORWARD_TESTS` 加咗四行（`c_venue_poor`／`c_third_up`／`c_days36_89`／`c_trip_cut`），`step_hyp_forward` 逐個 `ARMS` 跑 nightly；forward 總板由 tracker 自動寫。夠數 Telegram 走現有 `alert_now`。
- 單元測試：`test_au_hypothesis_forward.py`（快照封存補算、fit 拒絕 until ≥ START、家族 Holm、四 arm 登記／sha、各欄位推導含缺欄位 = 唔喺組別、舊快照補 `form_quality_runs`、同引擎 `preparation_cycle`／`days_bin` 一致、collect 端到端）。

## 重現
```
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/au_hyp_forward/coverage_and_history.py OUT.json
PYTHONDONTWRITEBYTECODE=1 python3 .agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py status --arm EXP-20261201-0N --output X.json
```
