# EXP-20270102-21 澳洲近績穩定性（consistency_score）兩個錯：預先登記量度

- **狀態**：📝 預先登記（2027-01-02，未跑任何重播、未睇任何結果）。I628：**只準備量度，未決定上唔上線**。
- **平台**：AU
- **改到嘅檔案**：`engine_core.py` 加兩個研究開關（預設關＝逐位不變）；測試 `tests/test_consistency_research_flags.py`；
  比較程式 `patches/au_consistency_fix_20270102/compare.py`。
- **搜索過嘅舊記錄**：EXP-20261103-02（第 2 點首次記低錯①）、EXP-20261227-05（D11 混合判法）、EXP-20261224-61、
  `au_dump_engine_leaves.py`、`au_daily_auto/resources/au_tabicl_frozen.json`。

## 兩個錯、兩臂（分開量，唔做合併臂）

| 臂 | 開關 | 舊行為 | 開咗之後 |
|---|---|---|---|
| ① 直接對位 | `WC_AU_RESEARCH_REPEAT_FIX=1` | `track_record_line` 有字串 `同場同程: 1:` 就當「直接對位」，唔理名次；2 戰以上反而唔算 | 解析 `同場同程: N:W-S-T`，完整紀錄、N ≥ 1 而且 W+S+T ≥ 1 先當直接對位；否則行原有「同場樣本」分支 |
| ② 輸距趨勢 | `WC_AU_RESEARCH_MARGIN_FIX=1` | 名次格冇 `(-xL)` 就成行唔計，頭馬永遠冇輸距 → 近仗贏過嘅馬趨勢計錯或者唔夠 3 個數 | 冇輸距而名次係第 1 → 當 0.0 L；有寫輸距（包括 `+xL`）照舊；第 10 名等唔受影響 |

- 兩個開關淨係喺 `_consistency_score()` 入面起作用，互不影響；**base ＝兩個都關**，臂① 只開①，臂② 只開②。
- consistency_score 唔係任何矩陣維度嘅 leaf（`dimensions.py` 權重 None），只經表現質素後備影響 `ability`；
  但佢係混合模型嘅直接輸入 `f_consistency_score`。所以預期 `ability` 有變嘅馬少過 consistency 有變嘅馬，混合模型會有更多變化。

## 第一步：純描述，唔睇賽果

每臂用正式重播各 dump 一次（base 同一份）：

    python3 .agents/skills/au_racing/au_wong_choi_auto/scripts/au_dump_engine_leaves.py --out base.json
    WC_AU_RESEARCH_REPEAT_FIX=1 python3 …/au_dump_engine_leaves.py --out arm1.json
    WC_AU_RESEARCH_MARGIN_FIX=1 python3 …/au_dump_engine_leaves.py --out arm2.json
    python3 docs/experiments/patches/au_consistency_fix_20270102/compare.py base.json arm1.json --until 2026-11-23
    python3 docs/experiments/patches/au_consistency_fix_20270102/compare.py base.json arm2.json --until 2026-11-23

- 只報：consistency 有變嘅匹數同場次、升跌匹數、|Δ| 平均／中位／最大、Δ 分佈、`ability` 有變匹數同場次，
  同埋其他 feature 欄有冇意外郁（應該只得 `performance_quality_score` 後備）。`compare.py` 唔讀 `pos`／`sp`。
- 另跑一次 base 兩次對比，要零差（確定性）。
- 如果某臂 consistency 有變 = 0 匹 → 係「冇接通」嘅徵狀，停低查，唔入第二步。
- 如果其他欄（後備以外）有郁 → 停低查。
- 第一步數字寫返入本檔「第一步結果」先，之後先開第二步。

## 第二步：D11 同一把尺、凍結混合模型只換輸入

**數據窗**：只用 2026-11-23 或之前嘅 dev（同 -61／-05：4,748 場、2026-08-05 → 11-23；計分窗 2026-10-19 → 11-23）。
11-24 起 holdout、紙上 forward 一律唔掂。

**「凍結只換輸入」嘅定義**：

1. 用現行正式引擎（S2 開，同 live 一樣）重播三份特徵：base、臂①、臂②（同 -61 `replay_official.py`／`prepare_cloud.py`，加對應環境變數）。
2. TabICL（`tabicl==2.2.1`、`n_estimators=2`、`random_state=20261222+2×fold`、頭 60 賽日打底、每 14 曆日一折）
   **每折嘅訓練 context 一律用 base 特徵同標籤**；只係測試折嘅行換成臂嘅特徵。即係模型（context）唔變，只換輸入。
3. 混合權重同校準：每折用 base 跑出嚟嘅權重（只用之前折擬合），臂直接套用，唔為臂重新擬合。
4. 引擎分 `ability` 同混合入面嘅引擎 logit 一齊用臂嘅值（佢就係輸入之一）。

**點解唔直接用 `au_tabicl_frozen.json`**：嗰個 live 凍結模型嘅 context 係 2026-08-05 → 11-23 全段 dev（`dev_period`、`fit_folds` 0–3），
用佢喺 ≤ 11-23 評分，即係測試行本身連標籤都喺 context 入面，係 in-sample，唔可以做判決。所以第二步照 D11 walk-forward 切折。

**主指標**：每場頭馬 log-loss 差 Δll = ll(base 混合) − ll(臂混合)（正數＝臂好），按**賽日**聚類 bootstrap 10,000 次
（seed 20261222），報點估計同 95% CI。

**多重比較**：兩臂 Holm（α = 0.05，雙尾 bootstrap p）。

**護欄**：Gold、Good 點估計 > −1.0pp（同 D11）；另報場內 AUC Δ（CI 下界 > −0.0015）。

**判讀（寫死）**：

- 臂 Holm 後顯著而 Δll > 0、護欄都過 → 「值得開決定卡問 Kelvin」；**唔會自己上線**。
- Holm 後唔顯著 → 「未有證據改善」，照報點估計同 CI。
- Holm 後顯著而 Δll < 0 → 「改咗反而差」，照報。
- 護欄唔過 → 無論主指標點都唔建議。
- 只跑一次；唔准換窗、換指標、換模型設定、加合併臂去救。

## 要先準備（本機未有就唔跑第二步）

TabICL 冇獨立「權重檔」可以換：預訓練 checkpoint 由 `tabicl==2.2.1` 喺 Colab 自己拎，「模型」其實係 checkpoint ＋ 訓練 context。
所以要嘅係：

1. -61 base 特徵／標籤（或者用現行引擎重播）：`features.csv.gz`、`labels.csv.gz`（Colab 單 `au-mix-rejudge-20261224` 或外置碟
   `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/`）。本機冇確認到存在。
2. `patches/au_tabicl_20261222/run_tabicl.py` 現時只收一份特徵（`run_walk_forward` 訓練同預測用同一個 `X`），
   要加一個「訓練用 base、測試用另一份」嘅入口（例如 `--test-features`）；同埋輸出每折混合權重，畀臂套用。
3. 判決程式：`evaluate.evaluate_predictions` 係「混合對引擎」，呢度要「臂混合對 base 混合」嘅配對比較、Holm；要另寫 `judge.py`，
   喺跑之前提交，用 base 對 base 試跑要出 Δll = 0。
4. Colab 額度（三份特徵 × 折數嘅推論）。

以上未齊之前，只做第一步。

## 限制（預先講明）

- 同一段 dev 第六次睇，唔係新證據。
- 訓練 context 係舊 consistency 寫法；「只換輸入」量到嘅係現有模型對新輸入嘅反應，唔係重新訓練後嘅效果。重訓效果要另開實驗。
- EXP-20261103-02 當時試改①見過 2,264 匹 consistency 郁、156 場次序變（舊引擎版本，唔係今次結果）。

## 第一步結果

（未跑）

## 第二步結果

（未跑）

## 第一步結果（2027-01-02，5,047 場／49,184 匹，到 2026-11-23；冇讀賽果）

| 臂 | 穩定性分有變 | 升／跌 | |Δ| 中位 | `ability` 有變 |
|---|---:|---:|---:|---:|
| ① 直接對位要真係上過名 | 5,231 匹（10.6%）、2,991 場 | 1,181／4,050 | 2.70 | 1,136 匹、675 場 |
| ② 頭馬當輸 0 L | 5,562 匹（11.3%）、2,648 場 | 2,589／2,973 | 3.00 | 608 匹、308 場 |

其他欄只有預期下游（`performance_quality_score`、`form_quality_score`）有變。

## 第二步補充（未跑、未睇任何結果時加）

主判仍然係兩臂「凍結只換輸入」＋Holm。另加一條**描述**：兩個錯一齊修，訓練同測試都用修正後特徵（重訓），只報 Δll 同 CI，唔判 PASS。
