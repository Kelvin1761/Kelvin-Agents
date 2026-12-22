# AU 初步特徵欄位（未證實賽前版本）

輸出 `features_preliminary.csv.gz` 只供檢查資料，未可訓練或判斷。
來源是凍結 dev pack 的 Logic 和 Formguide；Logic／Formguide 抓取時間及派生摘要的賽前性未證實。嚴格早於賽日的往績仍可能被賽後修訂。

| 欄位 | 落注前可知的理據／限制 |
|---|---|
| race、date、n | 場次、賽日、馬號作識別；檔案是否賽前版本未證實。 |
| distance_m | 公布賽程的路程；存檔賽前性未證實。 |
| barrier | 公布排位的檔位；存檔賽前性未證實。 |
| weight_kg | 公布負磅；存檔賽前性未證實。 |
| prior_runs | Formguide 中日期早於今場的可解析往績數；可能有漏解析或賽後修訂。 |
| prior_formal_runs | 同上，去掉 parser 判為試閘的往績。 |
| prior_finishes_known | 以上正式往績中可解析名次數。 |
| prior_wins | 以上正式往績的頭馬數。 |
| prior_top3 | 以上正式往績的前三名數。 |
| days_since_last | 最近期可解析往績（包括試閘）距今場的日數。 |

場地狀況、出馬名單及馬匹數的賽前性未證實，不列作主特徵。現有 Logic 包含市場與事後摘要，故沒有使用預存引擎分、leaf 或總分；真正重新評分前須隔離所有輸入、清除或重新計算摘要，並驗證不會讀 pack 外資料。今場市場價、SP、賽果不輸出。引擎分亦可能受上述場地狀況及出馬名單影響，不能只隱藏原始欄就當安全。

實跑：110 日、4,752 個 Logic 場次、46,718 行；這不是結果配對後的有效場數。Parser 可辨識的往績中，日期不早於賽日或無日期的剔除數為 0；parser 不能辨識的格式不包含在這數字，故不能視為全部往績已檢查。`prior_wins` 等的 0 可以代表有往績但沒有可辨識名次，須連同 `prior_finishes_known` 解讀。詳細逐日場數及每欄缺值率見輸出目錄 `summary.json`。

---

## v2 完整引擎重播：報告專用 leaf 血緣審計（`dimensions.py:44–72`）

以下列出 `au_racing_engine/dimensions.py:44–72` 入面全部 9 個 `report_only=True` leaf 嘅實際計算來源、檔:行、保留／剔除決定同限制。
全數 9 個 leaf 均**唔讀當場市場價、賠率、SP、BSP 或當場賽果**，屬設計上賽前已知輸入，故喺 `features.csv.gz` **全部保留**（唔改特徵集）；但如 `astra_review_v1.md:36` 所記，歷史存檔 `Logic.json`／`Facts.md`／`Formguide.md` 本身嘅實際抓取時間未能逐場獨立證明。

| Leaf（`dimensions.py` 行） | 計算來源（檔:行） | 實際輸入欄位 | 決定 | 賽前限制／註 |
|---|---|---|---|---|
| `trial_score` (L47) | `engine_core.py:1379–1430`、`_trial_places` `engine_core.py:1935–1948` | `facts_section` 過往 `\| 試閘 \|` 名次、`career_race_starts`、`trial_count`、`_is_maiden_race()` | 留 | 過往試閘名次；≥6 場正式賽時固定中性 60。未逐場核實 Facts 抓取時間。 |
| `sectional_score` (L48) | `engine_core.py:1480–1684` | `_official_entries()` 嘅 `pi`/`trajectory`、`_forgiveness_count()`、`timing_600m_avg_speed`、場地標準 L600、`target_distance_line`、當場路程／地況／出馬數區間 | 留 | 過往正式賽段速與當場賽程背景；無市場／賽果。未逐場核實 Facts 抓取時間。 |
| `class_score` (L54) | `engine_core.py:2614–2622`、`class_rating.py:49–65`、`_latest_run_good` `engine_core.py:2596–2605`、`_class_move_today` `engine_core.py:2457–2469` | `career_race_starts`、上仗相對名次（`_official_entries()[0]`）、上仗獎金 vs 今場獎金（`today_class_move`） | 留 | 實際上經 `CLASS_SCORE_LIVE_WEIGHT=0.15` 入 `class_weight` 維度（`dimensions.py:17–18,92`）。 |
| `weight_score` (L56) | `engine_core.py:2795–2807`、`class_rating.py:122–139` | 今場負磅 `horse_data["weight"]`、`_is_handicap_race()`、`_class_move_display()` | 留 | 排位與賽程公布值；無市場／賽果。 |
| `distance_score` (L57) | `engine_core.py:2809–2813` | `data["track_stats_line"]`（`track_going.same_distance` 生涯同程戰績） | 留 | 生涯同程統計（來自 `Facts.md`，`data_prep.py:1266`）。 |
| `formline_score` (L59) | `engine_core.py:2876–2962`、`_formline_rows` `engine_core.py:2286–2317`、`engine_core.py:2535–2553`、互動調整 `engine_core.py:761–805`；writer `.agents/scripts/inject_fact_anchors.py:978,1042,1096–1097,2533–2547,2622–2626` | `Facts.md` `🔗 賽績線` 表嘅 `opponent`、`next_class`、`next_result`、`strength` 與 `formline_line` 標題（`data_prep.py:1276`） | 留（附條件） | 現行 writer 已有 `_AS_OF` 截點（`r['date'] >= _AS_OF` 剔走），並傳 `_AS_OF` 畀 `_sb_index_lookup`。**限制**：`inject_fact_anchors.py:2545` 明言可見摘要本身無法證明 PIT，若舊 run 抽唔到 `_AS_OF`（L2624–2626）則對手後續走勢冇時點上限。建議總指揮抽查 pack `Facts.md` 內 `AU_FORMLINE_EVIDENCE` 註解嘅 `as_of` 欄；如有缺失應改為剔走 `f_formline_score`。 |
| `consistency_score` (L60) | `engine_core.py:2964–3041` | `recent_form`（`data_prep.py:1263`）、`_official_entries()` 輸距、`_forgiveness_count()` | 留 | 過往正式賽名次與輸距；無市場／賽果。 |
| `health_score` (L62) | `engine_core.py:3282–3331`、`_spell_days` `engine_core.py:2429–2445` | `latest_official_date`（或 `_official_entries()[0]["date"]`）距今場賽日日數（唯一活分支，`spell_only`） | 留 | 只有 59/60/61 三值，純出賽間隔；無健康／獸醫／市場／賽果輸入。 |
| `confidence_score` (L63) | `engine_core.py:3226–3280` | 13 個非市場錨點（`recent_form`、`engine_line`、`formline_line`、`sectional_trend_line`、`track_record_line`、`going_stats_line`、`stage_stats_line`、`tactical_nodes`、`trainer`、`jockey`、`_tactical_scenario_text`、`_meeting_bias_brief`、`_current_jockey_history_brief`）＋ `career_starts`、`style_confidence`、`speed_map.source`、`formline_rows`、騎師過往座騎數 | 留 | 無市場／賠率／SP／賽果輸入。`formline_line`／`meeting_bias` 同上受 `Facts.md`／`Logic.json` 抓取時間核實限制。 |

### v2 重播其餘時間與名單保護

- **S2 參考 as-of**：`replay_features.py` 強制讀 `<pack>/corpus/au_dev_racing/AU_SB_FullTime_Events.json.gz`（缺檔即停，絕不回退本機 live 表），逐賽日只保留 `first_seen` 為有效 ISO 日期而且 `<= 賽日` 嘅事件（缺 `first_seen` 或未來日期一律剔走，逐日計數寫入 `summary.json` 嘅 `s2_daily_asof`）。並按 `(path, mtime, date)` 快取 lookup 避免同日重複求解。
- **名單先鎖**：`features.csv.gz` 輸出賽前 `Logic.json` 全部馬匹（`field_size` 同場內平均用同一名單）；`labels.csv.gz` 左接賽果（配唔到 `finish_pos=""`），訓練時剔走缺標籤馬但測試日全部馬都要出預測。`Logic.json` 無帶時間戳嘅退出標記，故唔按賽果反推退出馬。
- **場地別名核實**：精確場地名配唔到時，只喺「同日＋同場號＋≥70% 賽前名單馬名相同＋唯一候選」時接受別名，否則照剔（≥2 候選計入 `race_ambiguous_track_alias`），逐對寫入 `summary.json` 嘅 `track_aliases`。
