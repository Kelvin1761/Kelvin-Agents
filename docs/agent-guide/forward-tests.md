# Forward／shadow 測試點登記（逐旺財）

> 由 `AGENTS.md` 逐字搬出（2026-12-23，瘦身）。**效力同 `AGENTS.md` 一樣**；同主檔有衝突以主檔為準。

### Forward 測試一律登記入追蹤表（夠數一定要 Telegram）

**規則：每個 forward／shadow 測試（「夠 N 場／N 日先判」），第一次夠數可以做實驗嗰刻一定要推 Telegram 俾 Kelvin。**
新開 forward 測試嘅同一個改動入面就要登記，唔准淨係寫喺實驗記錄或者 `runlog.warn`（AU `au_notify.send` 唔推 warning）。

- **AU**：加入 `.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py` 嘅 `FORWARD_TESTS`
  （`status_file` 讀狀態檔，或者加新 `kind`）。scheduler `step_forward_tracker` 每晚更新，第一次夠數
  經 `alert_now` 推一次（state 記喺 `work/au-forward-tracker-state.json`）。原因：2026-11-01 發現 AU 三個
  forward 測試冇一個會推 Telegram，S2 forward（EXP-20261016-03）連 scheduler step 都冇。
  **新模型混合排名撤回監察**（`model_blend_live`，EXP-20261224-61，D11 試上線）：只計晚更全場賽前快照入面有用混合嘅場次，
  夠 1,000 場**而且**夠 10 個賽日先判一次並凍結（未齊就繼續收，唔通知）；頭馬 log-loss 差 95% 上界 <0 兼同版本歷史重跑同向先建議撤回、下界 >0 留低、跨零維持現狀（2026-12-29 版）。計法 `au_daily_auto/au_model_blend_forward.py`。

- **Tennis**：每日覆盤後由 `tennis_wc/publish/telegram.py` 嘅 `forward_milestone` 檢查 K253 精選、實力分同機器學習勝率。
  四個監察共用 `data/logs/featured-forward-state.json`，各自按下面嘅判決點凍結同通知。原精選測試（EXP-20261105-10）已停。
  新開 tennis forward 測試要喺同一處加。精選 shadow arm（紙上、唔發、唔上板）登記喺 `tennis_wc/select/featured_shadow.py` 嘅 `ARMS`，
  由 `shadow_forward_milestones` 推（現有 `cap3`：賠率 <3.0，EXP-20261116-14；`no_game_hcp`：剔走全場讓局，EXP-20261120-51；`max_disagree20`：唔揀模型同市場差距 >20pp，EXP-20261125-10）。Tennis 投注推送只有精選（**23:00 主 card**，包 21:00 靜靜揀咗嗰批；09:00 補充；Kelvin 2026-11-20 由 21:00 改）。
  **K253 執屋（Kelvin 2026-12-28 批）**：精選揀注規則合成一條（`featured.rule_pool`；新規則名 `featured-k253-v1`，由零計，加「只做巡迴賽／WTA125／挑戰賽」，其餘門檻數值不變；每日 10 注上限喺開始收數之前取消，合資格全出，Kelvin 2026-12-28、K256）。
  `featured-k253-v1` 由 2026-12-29 賽日起獨立計，`forward_milestone` 同總板登記。首次有 250 注已結算（唔計 VOID）就按賽日同封存順位取首 250 注，報一次 ROI 同 95% bootstrap CI，凍結樣本、數字同訊息。通知失敗重試原訊息，系統唔會自動改規則。
  shadow arm `no_odds_cap`、`no_game_hcp`、`max_disagree20`、`no_data_gate` 由 `featured.K253_SINCE` 起停收新注（`ShadowArm.stopped_since`；紀錄、已凍結判決保留，總板標「已停」）；
  `cap3` 剔爭議賽果後「已結算＋未結算」夠 250 就停收（`stop_after`），250 判完唔會再判 600。終判保留同期舊規則數字，只有生效後曾讀唔到凍結狀態嘅輪次先會報缺輪。保留 `pre_max20`（舊現役規則撤回對照）、`elo_v2` 同最早價走勢。
  **機器學習勝率撤回監察**（EXP-20261227-02 A，總板 id `ml_alone`）由 `select/ml_forward.py` 計。只計實際用 A 嘅賽前預測，夠 3,000 場同最少 20 個賽日先凍結一次。A 減舊公式每場 log-loss 嘅 95% CI 下界 >0 就建議撤回，否則維持試上線；`forward_milestone` 通知 Kelvin。
  **過往賠率實力撤回監察**（EXP-20270102-17，Kelvin D39 批，總板 id `past_odds`）由 `select/past_odds_forward.py` 計，結構同上面一樣（共用 `elo_forward.comparison`）。混合係正式勝率（賽局、盤數等衍生定價跟住用），只用喺男子 ATP 主巡迴賽同大滿貫（挑戰賽、UNKNOWN、團體賽、所有資格賽（連大滿貫／ATP 1000，按原始輪次 `round_labels.draw_round` 判）、女子賽、雙方未各有 3 場照用 A，`pricing.model.past_odds.reason` 寫明）。只計混合真係用咗（`past_odds.used`）而且就係 `player_a_probability` 嘅賽前預測：混合（`past_odds.probability`）減 A 本身（`ml_alone.probability`）每場 log-loss；首次夠 600 場兼最少 20 個比賽日判一次、1,500 場再判一次。95% CI 下界 >0 建議撤回，跨零維持試上線。`ml_alone` 監察讀 `ml_alone.probability`（A 本身）、`elo_v2` 監察讀 `ml_alone.formula_probability`，兩個比較對象不變。係數缺、開關閂或者 A 停用（`TENNIS_ML_ALONE=0`），監察唔跑、亦唔砌輸入。撤回＝`TENNIS_PAST_ODDS=0` 或者清空 `model/resources/past_odds_coef.json`；之後 `ml_alone.prediction_allowed` 對 `past_odds.used` 嘅舊預測回傳假，唔准再用嚟定新價。
  `pre_max20` 只計完整配對日，600／2,500 注各凍結一次。現役減舊規則 ROI 嘅賽日 bootstrap 95% CI 上界 < 0 先建議撤回；包含零或計唔到 CI 就保留，已凍結判決照錄。
  UTR／ITF 唔再抓逐場盤口頁、唔再定價（`ingest_odds.tier_policy`；級別未明照抓兼報警），列表頁同賽果照入庫。
  **歷史回看限制（總指揮覆核，2026-12-28）**：12-01 至 12-21 共 0／21 日可完整重播：12-01 冇輪次紀錄（涉及 7 注）；12-02 至 12-21 價格版本缺失或晚於輪次。舊精選 107 注有 29 注不合新限制（差距 28、賠率 3，有重疊）；餘下 78 注中 74 注已結算，事後 ROI +9.5%［−12.1%, +30.3%］。區間跨零，亦不代表新規則實際選注。
  **Sportsbet 對 Betfair 紙上測試**（EXP-20261116-23）**已停**（Kelvin 2026-11-30，012bbf87）：唔再寫新決定、唔再推 milestone，總板顯示「已停」。
  `scripts/tennis_betfair_tick.py`（launchd `.betfair`，每 15 分鐘，AU 只讀 Betfair client，credentials `~/.wongchoi_betfair.env`）照抓 `MATCH_ODDS`，
  改餵 **精選 vs Betfair 收市價診斷**（EXP-20261201-10，`select/betfair_clv.py`，表 `betfair_clv`，18:00 覆盤後記錄；`tennis-wc betfair-clv`）——只診斷，唔准用嚟調模型或改精選規則。
  **實力分新版撤回監察**（EXP-20261224-38，D5，2026-12-24 試上線，2026-12-28 起做嘅預測先計）：`forward_milestone` 喺 600／1,500 場（最少 20 個賽日）各判一次，
  新版減舊版 log-loss 95% CI 下界 >0 就建議退回；總板 id `elo_v2`，計法 `select/elo_forward.py`。補返漏收賽果（D6）之後另開一條由零計。

- **NBA**：加入 `.agents/skills/nba/nba_daily_auto/nba_forward_tracker.py` 嘅 `FORWARD_TESTS`（指住一個凍結評估腳本，
  要有 `status`／`evaluate(only=...)`）。postgame `_forward_tracker` 每晚跑，第一次夠數自動評估一次、凍結結果並經
  `notify_once` 推 primary。舊 `nba_experiment_readiness.py` 隨 EXP-20261103-16 刪咗，呢個係替代（EXP-20261109-04）。

**Forward 總板**（2026-11-25）：四個 tracker 跑完都會寫 `<WongChoiControl>/forward_tests/<domain>.json`
（`shared_wong_choi/forward_board.py`），`健康.sh` 一個地方睇晒，仲捉「tracker 自己停咗」。判決同推送照舊喺各 domain；
新開一種 tracker 就要喺同一個改動加 `forward_board.publish(...)`。

**細樣本唔准推翻大樣本（Kelvin 2026-12-22，EXP-20261222-32）**：HKJC 歷史回放（dev 四季）做得到嘅問題，由歷史主判，默認上 Colab 跑；
forward 只做安全監察同歷史答唔到嘅問題（賽前賠率、即場、冇儲低嘅快照）。forward 要 CI 支持先可以建議退回／入分；跨零＝「未分到，維持現狀」，
打和唔算退回理由。向 Kelvin 提建議一定要並列歷史判決、forward 場數同 CI。係數用過該段資料擬合嘅，直接開／關回放屬樣本內，要逐季重擬合先可以支持入分。
原因：60 場判法有 21% 機會錯手退回有用組件，2026-12-17 退回咗兩個歷史 PASS 組件。

HKJC 每個 forward／shadow 測試（「夠 N 場先判」）都要加入
`.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py` 嘅 `FORWARD_TESTS`。
賽後第一次夠數（或者冇累積）會即刻 Telegram 一次；每週 review 列晒進度；規則完全預先登記嘅
A/B（`harness_ab`）夠數會自動判一次並凍結結果。**永遠唔會自動改模型** —— 上唔上線係 Kelvin 決定。
原因：2026-10-27 發現兩個 shadow 早就夠數（53/20、27/20）、一個由頭到尾冇記錄，冇人知。

連贏跨池紙上測試（`crosspool_qin`，EXP-20270101-06）由上線後首個香港賽日開始，150／1,200 場各按完整賽日凍結一次，四個 e 嘅單尾 t 下界全正先過，兩次均推 primary；連贏同位置 Q 紙上 ROI 只報。

外隊香港標準三臂（EXP-20261214-04）累計 60 匹次判一次。新減舊嘅 Spearman 點估計跌逾 0.05，或 Gold／Good 跌，須同一項按賽日聚類嘅 95% CI 上界 < 0 先建議撤回。每項至少要有兩個可比較賽日，按日重抽 2,000 次（seed 0）；跨零、掂零或欠 CI 都唔支持撤回。D20 起「保留試上線」指保留紙上對照。已凍結判決沿用原文。

### 撤回前覆核歷史（2026-12-29 版，由上線日起首次判決生效）

下表嘅未判測試共用 `shared_wong_choi/rollback_verdict.py`。達標沿用原尺。要建議撤回，同一版本、同一指標嘅 forward 95% CI 同歷史 dev 重跑 95% CI 都要完全落入有害範圍。掂界、跨界或者兩段方向唔同就維持現狀。forward 已見傷害但歷史缺失、壞檔或版本對唔上，總板同通知會要求歷史重跑。判決點同樣本次序沿用原登記。歷史登記應喺判決前完成；事後補交畀 Kelvin 覆核，已凍結結果只會重送原判。

| 平台及測試 key | 判決點 | 有害方向及其他原有條件 |
|---|---|---|
| NBA `featured_backfill` | 首 100 注 | `roi` 上界 < −5%。達標仍要下界 > 0 |
| NBA `featured_v2_rollback` | 累計 150 注嘅首個完整賽日 | `v2_minus_v1_roi` 上界 < 0，兼保留原下界 < −5pp |
| NBA `featured_v3_points` | 累計 150 注嘅首個完整賽日 | `v3_minus_v2_roi` 上界 < 0 |
| 香港 `model_blend_live` | 300／700 場各一次 | `win_ll_gain` 上界 < 0。300 場即發「安全警報：建議先停」，等 Kelvin 決定；700 場要兩段證據先建議撤回，下界 > 0 留低 |
| 澳洲 `overseas_rating_proxy`／`debut_neutral`／`lpos_live_forward` | 分別 100／700／2,500 場 | v3 fixed_rule 嘅 Gold、Good 或原有排名退步指標，要同一項 CI 確認。原有勝出條件照用 |
| 澳洲 `speed_live_2000` | 2,000 場 | `dlogloss` 下界 > 0。AUC、Gold、Good 照報；達標照用 log-loss 尺 v2 |
| 澳洲 `au_tabicl_paper`／`model_blend_live` | 分別 2,000 場兼 40 日／1,000 場兼 10 日 | 分別用 `delta_ll_engine_minus_mix`／`win_ll_gain` 上界 < 0。TabICL 達標仍要全套護欄通過 |
| 澳洲 `trainer_residual_autorollback` | 每個改寫版本最多三個不重疊嘅 7 賽日窗口 | `dlogloss_per_runner` 下界 > 0，兩段證據同向先可以自動退回該版本嘅上一版並鎖定。連續三窗點估計 > 0 只發提示。已鎖定指針同舊窗口沿用原狀 |

**歷史登記格式。** 總指揮覆核後手填 [rollback_history.json](../../.agents/skills/shared_wong_choi/rollback_history.json)。頂層 `schema` 為 `rollback-history/v1`，`tests` 按 tracker key 分組，每組係紀錄陣列。每份獨立歷史回放填一行，有齊以下欄位先可用。

| 欄位 | 定義 |
|---|---|
| `key`、`experiment`、`metric` | tracker key、原登記嘅 EXP 編號、上表嘅指標名。fixed_rule 用原尺輸出嘅指標 key。同一比較只接受一筆吻合證據 |
| `harm`、`estimate`、`ci95` | `below` 或 `above`、歷史點估計、由低至高兩個有限數值。ROI 差用比率，−5pp 寫 −0.05 |
| `corpus`、`date_range` | 可追溯嘅 dev 語料名稱或路徑，以及首尾兩個 ISO 賽日。最後一日要早過 forward 樣本起點 |
| `commit`、`version` | `commit` 係歷史重跑所用比較模型嘅完整 Git SHA。今版比較基準封喺 `rollback_verdict.MODEL_COMMIT`。固定模型可省略 `version`，如填就要同該 SHA 一樣；練馬師要填實際「新版本 ID/對照版本 ID」 |

香港形勢、澳洲 L600、檔位、老馬組、FQ、速度 1,000 場同 S2 已判。今版沿用佢哋既有嘅判決同規則。

網球 I516 跨週疲勞 32 欄撤回監察已預先登記，尚未啟動。判決日、歷史及 forward 雙重 95% 條件、啟用時嘅標籤及里程碑位置見 [EXP-20261230-02](../experiments/EXP-20261230-02-tennis-fatigue-live.md)。
