# EXP-20261222-40 AU TabICL challenger

**已預先登記（Opus，2026-12-22 20:4x，未睇任何候選預測）。** 凍結 dev：2026-08-05 至 2026-11-23，110 個賽日；pack manifest 預期 4,213 場，並非本腳本已核實的場數。

假設：只用賽前可得資料的 TabICL 和引擎混合，可改善場內頭馬 log-loss。資料只用上述凍結 dev。排除 `au_corpus_exclusions.json` 列明賽後抽取的場次。使用凍結賽前快照前須逐欄確認取得時間及來源，往績只能用嚴格早於當日的資料；不重建今天資料成歷史特徵。評估用 SP 只放本地評估（`labels.csv.gz`），絕不進訓練特徵或 `run_tabicl.py`。

計劃頭 60 個賽日訓練，其後每 14 個曆日一折。由於 walk-forward 折外預測由第 0 折開始產生，評估器以第 0 折做校準 warmup，其後各折的引擎溫度、TabICL scale 及混合權重**只使用過往折（`fold < k`）預測**擬合；各折日期不可重疊。主指標每場頭馬 log-loss：引擎減混合（`nll_engine - nll_mix`），正值代表混合較佳；賽日配對 bootstrap 10,000 次、seed 20261222。另報 Gold（capture-at-4）、Good（positional）、頭二命中、頭馬命中（全部重用 `shared_racing/eval_metrics.py`）與 SP 市場差距（列明全場 SP 覆蓋場數）。提議條件：混合 Δll 的 95% CI 下界 > 0，頭二命中差的 95% CI 不顯著為負（上界 ≥ 0）。此條件只是研究草案，不能取代 AU 合約 m3、排名護欄、null、leakage audit 或 Kelvin 的上線決定。

功效：`evaluate.py --power` 已實作（**未跑真資料**）。設計上完全唔讀 `pred.csv`（傳 `--pred` 直接拋錯），用真實場次結構（scored fold 賽日、場數、出馬數、引擎 `ability`）加模擬高斯對數勝算擾動（二分法校準 `tau` 令平均 `KL(p_true || p_eng)` 等於 0.005／0.010／0.015 nats/場），計 95% 賽日 bootstrap CI 下界 > 0 嘅 PASS 機率及近似 MDE@80%。注意此模擬屬理想化上界（未計有限樣本混合估計誤差）。

已寫腳本（`docs/experiments/patches/au_tabicl_20261222/`，待總指揮跑測試與真資料）：
- `replay_features.py`：隔離環境重用現行 AU 引擎（同 `au_dump_engine_leaves.py`／`_ref/remote_runner.py`），重播前喺記憶體除走當場市場價／賠率／SP／賽果欄及 `facts_section` 頂層市場行（保留嚴格早於賽日之往績），強制檢查 `dev_dates.json` 及拒絕任何 `>= 2026-11-24` 日期；逐場次串流寫 shard 可續跑（單 process），輸出 `features.csv.gz`、`labels.csv.gz`、`summary.json`（含剔走原因、缺值率、同存檔 Logic `matrix_scores` 一致率、對 manifest 4,213 場對數差距）。
- `run_tabicl.py`：解除真資料封鎖，讀 `features` + `labels`（只讀 `race_id, horse_no, finish_pos`，絕不讀 `sp`），頭 60 賽日底、每 14 曆日一折輸出 `pred.csv`（`race_id, horse_no, date, fold, p_win, p_top3`）；保留 `--smoke` 及 `--fake`（HistGBT 本機串測）。
- `evaluate.py`：引擎（場內 softmax）、TabICL、混合（權重只用之前折擬合），10,000 次賽日 bootstrap seed 20261222；另備 `--power` 盲預測功效模擬。
- 單元測試：`test_replay_features.py`、`test_run_tabicl_real.py`、`test_evaluate.py`（保留原有 `test_build_features.py`、`test_run_tabicl.py`）。

未完成（須總指揮執行／判斷）：跑單元測試及 `./檢查.sh --quick`；喺外置碟／Colab 跑全量 `replay_features.py` 並對數 4,213 場；先跑 `evaluate.py --power` 睇 110 賽日實際有幾多功效（註：60 底＋第 0 折校準後，計分窗約得 36 曆日，功效可能偏低）；跑 TabICL 並執行 `evaluate.py`；獨立驗證快照賽前抓取時間、欄位血緣及 B 級覆核。

## 登記時已核實（未睇候選）

- 全量重播：4,752 場 Logic，539 場冇有效賽果剔走，**保留 4,213 場／40,409 匹／110 賽日，同 manifest 差 0**。
- 重播分對當時存檔分場內次序相關：8 月 0.76–0.81 → 9 月 0.84–0.90 → 10 月 0.84–0.91 → 11 月 0.92–0.97。隨時間靠攏，符合引擎其後改版；未逐個改動證明。
- 限制：現行引擎喺 dev 期內調過，所以引擎基準係樣本內，對候選偏嚴；計分窗得 36 賽日 1,507 場。
- 功效（理想化上界）：Δll 0.005 = 49.5%、0.010 = 79.8%、0.015 = 91.3%。0.005 判唔到，「唔過」只代表冇 ≥0.01 嘅證據。
- 模型固定 TabICLClassifier(random_state=20261222+fold, n_estimators=2)，特徵＝全部輸出欄＋場內去平均；**唔再改**。只跑一次。
- 判決：Δll 95% CI 下界 >0 **同** 頭二命中唔顯著變差 → 「值得行 forward／holdout」，唔等於上線；上線問 Kelvin。否則 REJECT 照記。
- 上雲資料：特徵＋名次（dev 期，Kelvin 已批）；SP 留喺本機，只喺評估讀。

## 結果（2026-12-22 20:46，Colab L4，只跑一次）

計分 2026-10-19 至 11-23，1,507 場／36 賽日。**預先登記條件 PASS**（草案閘；未覆核、未開 holdout、未上線）。

| 對現有引擎 | Δll（正＝好） | 頭二命中 | 首選贏 | Gold | Good |
|---|---|---|---|---|---|
| **混合（主）** | **+0.0179 [+0.0065, +0.0289]** | +1.00pp [−0.38, +2.40] | +1.86pp [+0.17, +3.49] | +0.13pp [−1.04, +1.36] | +0.93pp [−0.62, +2.61] |
| TabICL 單獨 | +0.0156 [+0.0016, +0.0290] | +1.33pp [−0.16, +2.93] | +1.26pp | −0.40pp | +1.13pp |

同 SP 差距：引擎 0.1977 → 混合 0.1803（仍然遠差過市場）。副指標有多個比較，首選贏嘅區間冇做多重校正。

### 事後對照（`controls.py`，睇完結果先做，只診斷）

| 對照 | Δll |
|---|---|
| 同一批欄位、線性條件 logit（逐折向前擬合，ridge 0.002） | +0.0134 [+0.0003, +0.0268] |
| 線性＋TabICL | +0.0165 [+0.0034, +0.0299] |
| TabICL 加喺線性之上 | +0.0031 [+0.0007, +0.0056] |
| 場內打亂 TabICL（null） | −0.0002 [−0.0010, +0.0006] |

解讀：改善大部分似乎來自現有欄位嘅權重／尺度，而唔係 TabICL 特有嘅非線性。呢個係事後發現，要另開預先登記先可以當候選。

## Astra 覆核（v1 = FIX；v1 數字只當初步）

全文：`patches/au_tabicl_20261222/astra_review_v1.md`。要修：①S2 速度參考用咗之後先收集嘅往績（冇查 `first_seen`）；②出馬數用全名單，但場內平均用配到賽果嘅馬，構成賽果依賴；③335 場因場地別名配唔到賽果；④線性對照用全期標準差、剔咗平頭馬（統一後 +0.0132 [−0.0003, +0.0265]，跨零）。完整配對場次重算仍有 +0.0145 [+0.0031, +0.0262]。登記文 seed 寫錯：實際係 seed+2×fold（code 登記時已係咁）。

**v2 規則（未跑先寫）**：只修以上資料問題，模型、設定、切折、判決條件全部不變；v2 判決取代 v1，無論好壞。holdout 只留畀混合，v2 PASS 兼過正式護欄先開。
