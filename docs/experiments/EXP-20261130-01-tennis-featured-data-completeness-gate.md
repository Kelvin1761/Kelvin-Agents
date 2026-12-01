# EXP-20261130-01 — 網球精選數據完整度門檻（live）＋舊規則 shadow

- 日期：2026-11-30｜Domain：Tennis｜決定：Kelvin（「數據完整度唔夠就一定唔可以上」）
- 改動：`select/featured.py` `candidates()` 由賽日 2026-12-01 起要求兩位球員嘅發球 profile 都「可用」
  （引擎自己嘅定義：`model/serve.py` `MIN_SAMPLES`＝5 場、有 `hold_rate`），讀賽前定價證據 `profiles.serve_return`。
  唔另立門檻；唔用賽事級別（WTA 125／ITF 冇免費逐場發球數據，自然被排除）。
- 統一規則（Sol 覆核後）：**所有 family** 都要求兩位球員嘅 serve profile 可用。定價端 `pricing/props.py` `_Match` 建立時
  就為每場必寫雙方 profile 入證據（唔再靠 `holds()` 觸發），所以一個玩法有冇資格唔受同場其他盤口影響。
  畸形 `profiles`／`serve` → 該候選被拒，唔拋錯。（注意：令舊證據同重播多咗 profile 欄位。）
- Shadow：`featured_shadow` 新 arm `no_data_gate`＝舊規則（冇門檻），紙上記錄「冇門檻會揀咩」，**同 `DATA_GATE_SINCE`
  一齊由 2026-12-01 起**（之前冇紀錄）。現有 cap3／no_game_hcp／max_disagree20 嘅候選池維持舊規則（預先登記係
  「舊規則＋自己篩選」），唔隨 live 改變；佢哋對同期 live 嘅差距包含門檻差異，要睇自己篩選嘅效果就對同期 `no_data_gate`。
- 理由（原則，唔係結果驅動）：定價輸入唔齊，模型 edge 冇根據。描述性背景（只記錄，唔用嚟判）：11-06 起已結算精選，
  兩人 profile 齊 184 注 −34.0u（−18.5%）；唔齊 17 注 −8.7u（−51.4%）；冇 profile 12 注 −2.9u（−24.4%）。
- 對 EXP-20261105-10（精選 600 注前向測試）嘅影響：該試驗延續**舊規則序列** = 切換前（賽日 < 12-01）live 精選 ＋ 12-01 起
  `no_data_gate` 紙上注（`featured_shadow.old_rule_series`）；里程碑（250／600）、總板、card 進度都用呢個序列，
  已凍結嘅判決唔變。門檻後 live 精選另列為獨立序列（總板 `featured_gated`、card 加一行）。
- 判法（EXP-20261130-01，`featured.gate_comparison`）：**同日整個 arm 盈虧比較**，唔係只比較獨有注。分母 = 門檻後 live
  已結算注數，夠 600 先判。日差 = 當日 live 盈虧（單位）− 當日 `no_data_gate` 盈虧；只計兩邊當日全部已結算嘅日子；
  平均日差按日 cluster bootstrap（4000 次、seed 同精選一致、至少 10 日）。95% CI 上限 < 0 ＝ `GATE_HURTS`（門檻蝕底）；
  下限 > 0 ＝ `GATE_HELPS`；否則 `UNDECIDED`。夠 600 第一次推 Telegram（`gate_forward_milestone`），唔自動改規則，由 Kelvin 決定。
- 已凍結嘅精選（包括 12-01 21:00 已揀）唔會追溯剔走。
- 測試：`tennis-wong-choi/tests/test_featured_data_gate.py`。覆核：Codex 停派期間由 Opus 覆核；Sol 補審後按佢嘅發現改（本版）。

## 第二輪（Sol 覆核後）

- **畸形證據**：`data_complete` 嘅逐球員判斷抽成 `featured.usable_profile`，同引擎 `ServeReturnProfile.is_usable` 一個意思：
  `matches`、`hold_rate` 都要係有限數值（`1e999`／NaN／list／bool 一律唔算）、`hold_rate` 喺 0..1、`matches >= MIN_SAMPLES`。
  版本包好（`version: 1`）而巢狀值畸形，只淘汰當前候選，唔拋錯。
- **過渡日 2026-12-01**（`featured.TRANSITION_DAYS`）：嗰日嘅 live 精選喺 11-30 悉尼 21:37 已凍結，當時 `no_data_gate` arm 未上線
  （第一輪 shadow 到 23:41 先有紀錄），所以冇配對對照。已凍結選注保留不變，但嗰日（a）剔出門檻比較，
  （b）舊規則序列（EXP-20261105-10）只納入「可核實按舊規則、喺原輪次凍結」嘅紀錄：切換前 live；過渡日 live 限係喺
  `no_data_gate` arm 第一次出現（run log 或第一注 `featured_at`）之前凍結；過渡日嘅 `no_data_gate` 紙上注唔入
  （唔係原輪次，亦冇睇過已凍結嗰批）。12-02 起 `no_data_gate` 注照入。
- **EXP-20261105-10 判決顯示**：card 同總板一律優先用 `featured-forward-state.json` 已凍結嘅里程碑判決（`featured.display_verdict`：
  ≥600 睇 `"600"`、≥250 睇 `"250"`），唔再每日重算；未凍結先用即時重算。
- **EXP-20261130-01 配對資料**：新增 run log `featured_run_log`（live，每個 pass 跑完寫一行，包括零注）同
  `featured_shadow_runs`（每個 arm 每個 pass）。**配對日** = 非過渡日、live 跑過嘅每個 pass `no_data_gate` 都跑過
  （`featured_shadow.paired_days`）。進度同判決一律由同一份 `featured_shadow.gate_inputs` → `featured.gate_comparison` 出：
  只用配對日；分母 = 配對日 live 已結算注數（600）；「配對日入面冇注」＝真零注（0u），「冇 run log」＝缺紀錄、唔入。
  所以「600 注 live、60 日、零筆 shadow 紀錄」＝ 配對日 0、唔判（`test_600_live_60_days_zero_shadow_records_is_not_judged`）。
  Dashboard（`tennis_tracking._shadow_arms`）、card 進度行、總板 `featured_gated`、里程碑 Telegram 全部用同一個函數；Dashboard
  顯示 `progress`（live 已結算／600，有對照日數），唔再用 shadow 已結算數做分母。
- 限制：run log 由本版上線起先寫，上線前嘅日子（包括 12-01 之後、部署前嘅日子）冇 run log ＝ 一律當未配對，
  所以進度由部署後第一個完整賽日起計，係刻意保守。

## 第三輪（Sol 覆核後）

- **單一可用判準**：`model/serve.py` `profile_dict_usable(d)`；`ServeReturnProfile.is_usable` 同 `featured.data_complete`（證據格式驗完先叫）
  都用佢（`featured.usable_profile` 已刪）。測試：記憶體 profile 同 `asdict()` 答案一致。
- **過渡日 2026-12-01 舊規則序列**：只認原輪次（`featured.TRANSITION_OLD_RULE_PASS`：run_label `21:00`＋凍結時刻 `2026-11-30T10:37:47Z`，5 注）。
  23:41:09 嗰注、23:00／09:00 補揀、同 label 重跑一律唔入；唔再用 gate arm 出現時刻做 cutoff。
- **逐輪配對**：`featured_run_log`／`featured_shadow_runs` 加 `run_id`（`publish_featured` 兩邊傳同一個）。配對日 = live 每一輪（label＋run_id）
  shadow 都有同一輪完成紀錄，而且嗰日每個 live 注嘅 run_label 都對得上一個 run log 輪次。同 label 重跑出新注而 shadow 冇跟跑 → 未配對。
- **600 只計全結算配對日**（Kelvin 決定）：`gate_comparison.live_settled`、進度、總板、判決一律只數「兩邊都全部結算嘅配對日」入面嘅 live 注
  （`gated_live_series` 同源）。
- **已凍結 `no_data_gate:600` 判決**：總板 `featured_gated` 同 Dashboard 優先顯示 state 入面已凍結判決（`featured.gate_display_verdict`），唔重算。
- Dashboard shadow arm 說明改為分開講：規則類 arm 250 注先判；`no_data_gate` 係整個 arm 同日盈虧差、600 注先判。

## 定價重播（Opus 2026-12-01，發佈前）
`docs/experiments/patches/tennis_rebuild/replay.py`，凍結 DB 複本（外置碟 `scratch/tennis-replay2-20261201/copy.db`），2026-10-28→11-30，match 2,466、boards 3,234。
baseline = main 5208a2a3（之後 main 冇改 tennis src），candidate = 本分支。結果 178 處差異：177 處係新加證據欄位 `pricing_evidence.profiles.serve_return`（only in new），1 處 `predicted_mean` 0.069→0.068（11-08 set handicap）
—— 用系統 Python 3.9 重跑該日 = 0.069，同 baseline 一致；差異來自 Python 3.12+ `sum()` 改用補償加法（候選用咗 3.14 跑），唔係 code。**同一 interpreter 下數值差異 0。**
