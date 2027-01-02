# EXP-20270102-18 網球 Elo 賽事內次序／TE 縮寫撞名：對正式 A 嘅影響（I621 第一步）

- **日期**：2027-01-02｜**平台**：網球｜**狀態**：已登記，未跑（count、dev2023 都未跑過；寫呢份嘢嗰陣冇睇過任何結果）
- **範圍**：只量影響，唔改正式 code、唔寫庫（sqlite 一律 `mode=ro`），評分全部喺記憶體由頭重建。A（`tennis_wc/model/ml_alone.py`，EXP-20261227-02）凍結係數唔郁。
- **起因**：正式網球庫審計搵到兩個資料問題：
  ① 賽事內比賽次序倒亂：同一賽事所有場次 `match_date` 都係賽事開始日，`elo_builder._build_sackmann_elo` 用 `ORDER BY match_date, COALESCE(source_match_ref, provider_match_id)`（字串）排；4,727 個賽事有 1,123 個倒轉（Sackmann 由決賽寫起），Elo 用咗後輪結果先計前輪。
  ② TE 縮寫撞名：同一個「姓＋縮寫」係幾個真人，涉 5,058 行、178 個球員編號。
- **舊記錄**：EXP-20261224-35（去重／合併身份，REJECT）、-36（K 倍數，REJECT）都冇郁排序；-37 同 `ml_inputs.raw_facts` 已經照輪次排近況（I121），但 Elo 本身冇改。

## 1. A 嘅輸入經唔經呢個 Elo？（先答，唔係就停）

**經，但係只經一條窄路，而且唔會偷睇同一賽事。**
- A 嘅 28 欄（`resources/ml_alone_manifest.json`）入面，`z_rating_overall`、`z_rating_surface`（連埋 `m_rating` = 兩者相減）嚟自 `ml_inputs.v2_probabilities` → `elo_history.start_of_day_rating` → `player_elo_history_v2`，即係 `elo_builder` 寫嘅賽後評分。
- 其他欄（round／form／level／rank／serve 組件同原始往績）用勝率、排名、發球數據，冇用 Elo；`opponent_elo` 欄（builder 回填）只喺 `serve.py`、`*_buckets` 嘅平均值出現，A 用嘅五個組件冇讀。
- 訓練表同今次嘅日期 = 賽事開始日，`start_of_day_rating` 只讀嚴格早過嗰日嘅評分，所以**一個賽事自己嘅賽果一場都入唔到自己場次嘅 A 輸入**。①嘅影響只係：賽事內更新次序唔同 → 賽後評分唔同（Elo 有路徑依賴：預期勝率同 K 都跟當時評分／場數）→ 之後賽事嘅 A 輸入郁少少。預期幅度細。
- ②：EXP-20261224-35／-36 講 TennisExplorer 2026 年先有。如果 2023-12-31 或之前冇 TE 行，②喺 dev 期冇一場 A 輸入會變，**呢期量唔到**（腳本會照實報「冇一行改變，唔判」），要另開 forward 先答到。

## 2. 預先登記（睇結果之前寫低）

- **資料**：只用 2023-12-31 或之前。Elo 只讀 `match_date <= 2023-12-31` 嘅賽果；場次 = 身份修正後重砌嘅 A 輸入表（`tennis-refreeze-20261229/after/table.csv`）2021-07-05 至 2023-12-31、正式 A 會收（場地／級別齊）、而且主體同對手編號同現庫一致嘅行。（登記後、未計任何結果之前更正：原本用 A 凍結訓練表，但嗰份係身份修正前嘅庫砌，同現庫對唔返，接線閘截停。）2024 年或之後嘅賽果一行都唔讀。
- **主問題**：修好之後，A 嘅賽前機率準咗定差咗？幾多場會變？
- **兩臂，分開做、唔同時郁**，各自對現行 B0（同 builder 一樣嘅 SQL、排序、K、v2 語意，喺記憶體重建）：
  - ① 次序：一個賽事 =（來源、`tournament_external_id`、日期）；照輪次 Q1→Q2→Q3→RR→R128→…→F（`ml_inputs.round_order`）重排，同輪保持原次序，只喺原本嗰幾個位之間調（唔同賽事穿插唔變）。有一場輪次缺（BR、ER、空白等）或者冇賽事編號 → 成個賽事保持原次序並計數。
  - ② TE 撞名：分唔開真人，最少嘅修法係審計清單（178 個編號）涉及嘅 TE 行唔入 Elo，其他來源照用。冇清單就唔計。
- **A**：凍結模型（`ml_alone.load()` 全部閘要過），只換兩項評分欄，其他欄照訓練表；`ml_alone.features()`／`score()` 原封不動。兩邊都有 v2 先比（正式缺 v2 會退返舊公式）；覆蓋有變嘅場次另計數。
- **主指標**：每場 log-loss 差 Δ = loss(改後 A) − loss(B0 A)，**全部比較場次**平均（A 冇變嘅場 Δ = 0）；負 = 修正令 A 準咗。
- **CI**：按目標場次所屬賽事（來源、賽事編號、開始日）聚類，sandwich 標準誤 ×√(G/(G−1))，95% 常態 CI。
- **判法**（每臂獨立判；兩臂係兩條唔同問題，唔係揀最好，所以唔做多重比較校正）：
  - 95% CI 上界 < 0 → 「修正令 A 準咗」；下界 > 0 → 「修正令 A 差咗」；跨零 → 「分唔到」（修正可以當資料清潔做，但唔可以講 A 準咗）。
  - 次要（只報，唔判）：只計 A 機率有變嘅場次嘅平均 Δ 同 CI。
- **功效閘（唔讀 y，過咗先計）**：實際門檻 δ* = 0.0005／場（A 對現行公式優勢約 0.0078 嘅 1/15）。
  - 上限 = 每場 max(|d₁|, |d₀|) 平均（d₁／d₀ = 贏／輸時兩版 A 嘅 log-loss 差）；即係賽果點樣都好，|Δ| 都唔會大過佢。上限 < δ* → 唔計（「點都唔會有實際分別」）。
  - 否則假設真勝率 = 兩版 A 嘅 logit 平均，逐場變異 p(1−p)(d₁−d₀)²，se₀ = √Σ / N，80% 功效最細可量度差 MDE = (1.96+0.84)·se₀。MDE > δ* → 唔計（功效不足）。
  - 兩關都過先讀 y 計主指標。
- **接線閘**：B0 重建嘅賽後評分要同現庫 `player_elo_history_v2` 逐行一樣（差 <1e-6）≥ 99% 先判，否則停。
- **count mode**（唔讀 y，一開始就拎走）：報①②各自：Elo 輸入改咗幾多賽事／行、輪次缺保持原次序幾多、TE 行幾多；A 輸入（兩項評分）變咗幾多場同 |Δ| 分佈（p50／p90／p99／max）；A 機率變咗幾多場、分佈、過 0.5／1 個百分點、睇好邊個掉轉。
- 唔准睇完換窗、換指標、換門檻、換修法。

## 3. 點跑

```bash
cd tennis-wong-choi && .venv/bin/python -m pytest ../docs/experiments/patches/tennis_elo_order_20270102/test_run.py
.venv/bin/python ../docs/experiments/patches/tennis_elo_order_20270102/run.py count   <輸入表 table.csv> [--te-players <審計清單.csv>]
.venv/bin/python ../docs/experiments/patches/tennis_elo_order_20270102/run.py dev2023 <輸入表 table.csv> [--te-players <審計清單.csv>]
```

- `--te-players`：第一欄 = 撞名球員編號（有冇表頭都得）。預設庫 `~/Antigravity-repo/tennis-wong-choi/tennis_wc.db`，`--db` 可以換。
- 要 `ml_alone` 搵到凍結模型（`WONGCHOI_CONTROL_STATE_ROOT` 或 `TENNIS_ML_ALONE_MODEL`），否則直接停。
- 加速：輸入變咗但喺每棵樹（正反兩方向）都冇跨過任何分割點嘅場次，A 分數逐位不變，唔使重計（`unchanged()`，有合成測試證明）；NaN／近零一律重計。

## 4. 限制

1. **A 喺呢批場次係樣本內**：凍結 A 用 2021-07 至 2025-12 全部行訓練，即係學過舊（有次序問題）嘅評分。用 2023 年或之前量，會偏向 B0；結果「差咗」或者「分唔到」都唔可以直接當修正冇用。
2. 只量 A 透過兩項 v2 評分受嘅影響；舊公式（`formula_probability`）、v1 Elo、`opponent_elo` 回填都唔喺範圍。
3. 訓練表日期 = 賽事開始日，每日正式版用真比賽日（EXP-20261227-02 已知差異 ①）。如果同一賽事嘅賽果喺打緊期間已經入庫（記開始日），正式版較遲輪次會讀到包含今屆賽果嘅評分，嗰陣①會直接影響同一賽事，幅度可能大過呢度量到嘅；呢個要另外量，今次唔包。
4. ② 用「剔走」做修法，唔係真正分開身份；dev 期好可能冇 TE 行。
5. 過關只代表機率準咗，**唔等於贏莊家**。

## 5. 結果

（未跑）
