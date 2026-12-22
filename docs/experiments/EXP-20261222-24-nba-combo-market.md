# EXP-20261222-24：NBA 球員合併盤存檔盤點

## 預先登記（讀取報價資料及計結果之前）

只讀本機及外置碟現有檔案，逐檔處理；不讀 holdout／12-08 起賽果或報價。依 EXP-20261222-16 已登記 NBA dev 2026-11-01 至 12-07（包括兩日），較早資料只做來源盤點、不是回測；不動任何 production、排程、模型。資料日期不能確定則排除。SGM 以現存真報價為準，不用單腳乘積冒充真報價。

要找 PRA、PR、PA、RA、double-double、steals、blocks；記錄來源、抓取時間、賽事、球員、盤口、雙邊／單邊及抽水（1/大價 + 1/細價 − 1）。只將同場、同球員、同項目、同線、同一快照有效兩邊配對；重複快照不當獨立場次。

如有至少 10 個 dev 賽日雙邊價，仍須先做功效預估，不能以 10 日當功效充足：主要指標為配對每盤模型減去水市場 binary log-loss；次要校準及以事先固定規則選注的平注 ROI，對照同時可配對單項盤；以賽日 cluster bootstrap 2,000 次、seed 7 報 95% CI。模型只能用賽前凍結單項預測及嚴格早於賽事的歷史相關；無法證明 point-in-time 則不評分。多個盤型屬探索，不能挑勝者宣稱有效。

功效預估：合約 §6 現成工具只支援 AU／HKJC，未有可直接套用 NBA 二元盤的實證 power 工具；無合資格配對資料便無法估變異及可靠所需日數。預先用近似公式 N_days = ((1.96+0.84) × 日層配對差標準差 / 目標差)^2，目標 Δlog-loss = 0.01，雙側 α=0.05、80% power；只有取得足夠獨立賽日估 SD 才能算具體日數，並標為近似。未有 SD 不虛構結果。功效不足或未知則停在功效，不做績效回測；盤點與抓取設計繼續。

舊研究：EXP-20261222-06、-11、-16、-20（`/private/tmp/wc-nba-ou-review/docs/experiments/`）；不重做其單項盤及 SGM 研究。合約本身係 AU／HKJC；NBA dev 上界採 -16 原定窗口，不開其後資料。git HEAD `fb75a52be79cac661712410eace19766d67b41c8`。

## 盤點結果與功效

重跑：`PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_combo_market/inventory.py > docs/experiments/patches/nba_combo_market/results.txt`。只讀路徑日期 ≤ 2026-12-07 嘅兩種指定檔名，逐個 JSON 讀；掃描範圍詳見結果檔。以（日期、檔名）去重賽事；同場多快照計入檔案數但不重算賽事。

| 來源 | JSON 檔 | 唯一日期／場次 | 賽日 | 日期範圍 | 目標字串命中 |
|---|---:|---:|---:|---|---:|
| Sportsbet | 2,202 | 454 | 71 | 2026-04-10 至 12-07 | 0 |
| Ladbrokes | 13 | 13 | 4 | 2026-12-04 至 12-07 | 0 |

呢啲係所查存檔 census 計數，唔係隨機抽樣估計；95% CI 不適用。檔案讀取錯誤 0，日期不符排除 0；Sportsbet 兩個 research 欄位均 0 檔，故無法根據佢哋判斷較新版本有冇收錄；Ladbrokes 亦一樣。只憑字串掃描唔保證識別所有異名或編碼。每場可核實合併盤條數 0；雙邊、單邊、首日、抽水、SGM 合併腳真報價、每場均數及其 95% CI 均**無合資格觀測，無法估計**，唔係零抽水或莊家冇開盤。

合資格雙邊盤 0 個、0 個賽日，配對 log-loss 嘅日層標準差無法估計，功效未知；照預先規則停止，冇讀賽果、冇計模型機率／ROI，不能判有冇錯價。即使未來到 10 日，亦只係可考慮開始功效預估，唔保證夠。假設日層 SD 分別 0.05／0.10、目標 Δlog-loss 0.01，公式分別約需 196／784 個獨立賽日；呢啲係純假設示例、樣本 0、無 CI，並非本資料嘅實測功效或收集承諾。日間非獨立、每場不等數、缺價及多重測試都可能令所需日數更長，應以新收集嘅 dev 日層資料做 simulation，預先鎖定家族及 effect。

## 現有路徑與建議設計（只設計，未實作／未聯網驗證）

- Sportsbet：`nba_data_extractor/scripts/claw_sportsbet_odds.py` `_add_player_groups` 先取每場 SportCard，再只抓 Player Points／Rebounds／Assists／Three group；`_classify_market` 嚴格只收單項，`_research_markets` 只存全場總分及讓分，`_research_source_capture` 亦只存通過該 classifier 嘅來源。建議 research-only 擴充 group discovery 同獨立 canonical parser，保留 event／market／outcome ID、原始名稱、合併 stat、球員、線、兩邊價、狀態及 UTC 抓取時間；跟現有 decision input 隔離。先以實際免費公開回應確認 grouping 名稱及合約形狀，嚴格排除停盤、滾球、非全場及含糊映射；留錯誤、缺邊與缺 tab 狀態，唔好當零價。
- Ladbrokes：`nba_daily_auto/nba_ladbrokes.py` 的 `fetch_event_card` 已每場合併請求一次；`nba_engine/slips/pricing.py` `parse_event_card` 只匹配四種單項。若 event-card 已含目標 market，可在獨立 research projection 擴展，**額外 0 個 event-card 請求／場**；若原始 card 冇載入，需要先確認公開 API／分頁，額外數未知，唔可假設免費 endpoint 一定有。保留原 market／entrant ID、價格及 line，勿跟單項混淆。
- 每晚額外抓價請求：Sportsbet 如重用既有 SportCard，每場多 G 個新增 group 請求；G = 當場新目標 group 數，實際未量度；N 場即 ΣG_i，若另起獨立流程再加 N 個 SportCard。Ladbrokes 重用現有 card 如上為 0；須新 endpoint 則未知。重試、分頁、重複截點另計。呢啲係設計預算公式，唔係實測請求數。
- SGM 真報價另記完整腳 ID、同一截點各腳價、真組合價、狀態、報價時間及開賽時間，計真報價 ÷ 同刻單腳價乘積；唔用乘積代替真報價。Sportsbet 可研究 `nba_sgm_quote` 現有 multi-pricer，Ladbrokes 用 `nba_ladbrokes.quote_sgm` 的 BatchGetSGMPrices；組合資格、可否報合併腳未驗證。預先固定每場 K 組，Sportsbet 最多 N×K 次報價；Ladbrokes 理論每場 1 個 batch（每批上限未驗證，可能更多），都額外計重試。
- 實施前需獨立審核來源身份、同線配對、賽前時鐘、同場重複及容量；未批不更改 production、排程、模型。作業設計另需資料質素測試及不可變快照。上線與否交總指揮／Kelvin。

## 限制及舊證據

無掃描資料根其他目錄、外置碟其他目錄／壓縮檔、無日期路徑、其他檔名、API 原始回應或 12-08 之後檔案；無法聲稱全庫冇存。未驗證 snapshots 實際抓取時間是否早於開賽，故只作檔案存否盤點。沒有讀任何 holdout；未估真實所需日數，未計回測及 SGM 合併腳報價。

舊研究 -11 只就單項價差；-16 檢查里程碑組合，非合併盤，不能取代今次研究；-06／-20 嘅 SGM 倍數亦不適用於合併腳。以上引用原報告，冇重做。
