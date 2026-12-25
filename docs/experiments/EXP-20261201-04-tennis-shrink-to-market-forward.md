# EXP-20261201-04 — 網球「向市場收縮」紙上 forward（全盤定價 prop）

> 2026-12-26 由舊分支 `claude-tennis-shrink-fwd-20261201` 原文補返（最後改動 2026-12-01）；當時冇入 main，同之後嘅記錄有出入時以較新嘅為準。文中提到嘅 code 或證據檔可能只喺嗰條分支。

- 日期：2026-12-01 起｜Domain：Tennis｜批准：Kelvin 2026-11-30｜設計：Astra｜實作＋覆核：Claude 派 sub-agent
- **紙上、永遠唔改模型。** 上唔上線係 Kelvin。
- 合併嘅假設（`learning/hypotheses.jsonl`）：H-tennis-2026-11-25-1、-25-2、-27-1、-28-1、-28-2、-28-3。共通：模型同市場差距大時，
  殘差幾乎全部喺模型一邊（模型高過市場 ≥10pp 嗰批殘差 −22pp，市場殘差只 −1pp 左右；模型低過市場一邊對稱）。
  即係「往市場靠」可能系統性有益。呢個係**假設**，唔係已證實；呢個測試用出世後嘅新數據判。

## 預先登記規則（凍結；改任何一項 = 新實驗）

- 候選概率 = 0.9 × 市場去水概率（`market_prob_fair` = `model/market.py devig`，proportional，tennis 唯一標準）＋ 0.1 × `model_prob_raw`。
- 現行模型 = `model_prob_raw`（原始模型概率；`edge`／價值判斷用嘅就係佢）。已混合嘅 `model_prob`（市場＋0.10 權重）只做描述性欄位，唔入判決。
- 樣本 = **每個 prop 第一次賽前定價**嘅凍結值（模型、報價、去水三樣同一行、同一刻），賽日 `match_date >= 2026-12-01`
  （之前嘅唔計），只計 `scorecard=1`（見下），賽果 WON／LOST（VOID 剔走）。
- 指標 = 每個樣本日平均 Brier。樣本日 = 有 ≥1 個已結算、而且冇 PENDING 剩低嘅賽日（PENDING 超過 7 日就當遺留剔走）。
  配對差：d_model = 候選 − 現行模型；d_market = 候選 − 純市場。
- 判決 = **第一次有 ≥40 個樣本日嗰刻判一次，只用頭 40 日**（之後嘅日子唔入），之後鎖死。按日 cluster bootstrap 平均日差，
  4000 抽，seed 20261201，95% percentile CI。
  - **SUPPORTED**：d_model 同 d_market 上限都 < 0
  - **REJECTED**：d_model 下限 > 0（候選差過現行模型）
  - **UNDECIDED**：其餘；2027-01-31 仍不足 40 日 → UNDECIDED（`insufficient_days_at_deadline`，用現有日子判一次）
- 未判前**盲**：`status`／總板只顯示數量（凍結 prop、已結算、樣本日），唔計亦唔顯示 Brier。判決同 CI 鎖喺
  `shrink_forward_verdict`（單行，`INSERT OR IGNORE`）。
- 推送：第一次判決時 Telegram primary 一次（`publish/telegram.py shrink_forward_milestone`，state key `shrink:40`
  喺 `featured-forward-state.json`）；forward 總板 `tennis` 加 `shrink` 一行。

## 點樣保證「第一次定價」（之前草稿搵唔到嘅部分）

`prop_tracker` 對 PENDING 行**原地覆寫** `model_prob_raw`、報價同證據，所以事後還原唔到第一次。
新表 `shrink_forward_obs`（`store/shrink_obs.py`）喺 `store/ledger.py record_rows` 入面、upsert **之前**寫：
`INSERT OR IGNORE`（prop_key 主鍵，永不更新）；只收 `is_point_in_time = 1`（定價時間早過開賽）。
- 新 prop：第一次寫入同刻凍結。
- 已存在、但從未被重新定價（`updated_at = recorded_at`）嘅舊行（例如 11-30 傍晚已為 12-01 定價）：upsert 前先凍結現值（`source='unrevised'`），
  每日 milestone 步驟亦會補（`backfill_unrevised`）。已被重新定價過嘅舊行第一次報價已經冇咗，**唔收**。
- `scorecard`：`_Side.rows` 只喺模型同市場分歧到出 value 時先寫第二邊（b）。呢啲行係模型揀出嚟嘅，所以主樣本只計 a 邊（永遠寫）同
  `first_set_match` 四個結果；舊行補錄時用「value 行＋同 market 有非 value 兄弟行」判斷 b 邊。
- 報價時間：用嗰次定價用嘅賽前報價（唔係「全日最早 snapshot」；每日 18:00 為翌日定價，之後同日 refresh 會被忽略）。已經係 point-in-time，絕非走地。

## 洩漏
全部輸入（原始模型概率、報價、去水）都係第一次賽前定價嗰刻已有；賽果只用嚟結算標籤。capture 唔讀賽果、唔讀之後嘅價。
去水市場同模型用同一個報價 snapshot。b 邊選擇偏差已用 scorecard 剔走。

## 功效估計（事前，描述性）
用 2026-08-01 起歷史 point-in-time 已結算 `is_value=0` 行（14,596 行／105 日；用 prop_tracker 現存值作代理，同 forward 唔完全一樣）：
- d_model 日平均 −0.0199（SD 0.0193）：候選贏現行模型好大（呢個 REJECT 條件幾乎唔會觸發）。
- d_market 日平均 +0.00008（SD 0.0020）：呢個代理樣本入面模型相對市場冇增量資訊，候選≈市場。40 日 bootstrap 重抽 300 次，
  **SUPPORTED 功效 ≈ 1%**。
- 結論：**預期結果係 UNDECIDED**（候選好過模型，但追唔贏純市場）。SUPPORTED 要求模型有真增量；若歷史代理成立就唔會出。
  呢個結果本身有用：如果日後想靠「收縮」解決高估問題，上限就係市場水平。唔好開 SUPPORTED 以外嘅解讀。

## 檔案
`store/shrink_obs.py`、`store/ledger.py`（capture hook）、`pricing/props.py`（`scorecard_row` 標記）、`select/shrink_forward.py`、
`publish/telegram.py`（milestone＋總板）、`scripts/tennis_daily_schedule.py`（daily 接 milestone）、`cli.py`（`shrink-status` 唯讀）、
`tests/test_shrink_forward.py`。

## 判決（Opus 2026-12-01）：唔開（功效預估失敗）

- 功效預估（歷史 point-in-time 14,596 行／105 日代理）：SUPPORTED 功效 ≈1%（遠低於合約 §6 嘅 50%）→ 按規矩唔開。
- 答案歷史已經清楚：原始模型 Brier 明顯差過市場（d_model 日均 −0.0199 即候選大勝原始模型）；候選 ≈ 市場（d_market ≈ +0.00008）。
  即係**模型冇市場以外嘅校準資訊**，同 market_ruler 結論一致。而現行發佈 `model_prob` 本身已經係 `market.blend`（按 family 權重），
  所以「收縮」喺校準層已經上線。
- 真正未處理嘅係**揀注層**：`is_value_selection`／精選 `meets_formal_profile` 用 `model_prob_raw` 計 edge。假設帳（模型高過市場就高估）
  指向 edge 被誇大。下一步建議（另開 EXP，未開）：精選 shadow arm「用收縮後 edge 揀注」，同現行精選同日比較 ROI。
- 本分支嘅「首次報價凍結」（`shrink_forward_obs`，修正 prop_tracker 原地覆寫令第一次報價消失）有獨立價值，保留喺分支，將來評估要用時再發。
