# EXP-20261227-01 澳洲兩條「未用資料」用正式尺判（預先登記）

- **狀態**：已判完（2026-12-27）：**試閘備戰 PASS（值得砌入引擎），近績穩定性放低**。**平台**：AU。**起因**：EXP-20261226-10 判咗「值得跟」嘅 au stability unused、au preparation unused、au pace_perf unused。
- **假設**：喺純引擎底同混合底之上，加入原始資料嘅樹模型用 `au_logloss_ruler` v2 判，入頭三 log-loss 都會好咗。樹模型、折、欄位、seed 同 EXP-10 一字不改。

## 資料截至時間：邊條可以做

| 來源 | 時點 | 影響 |
|---|---|---|
| 原始欄 `z_*`（`au_factor_pack_20261224/build.py`） | 用賽日或之前嘅卡；往績同試閘日期嚴格早過今場；冇賽果、賠率、SP | 乾淨。限制同所有 AU 正式判決一樣：dev 期 Formguide 嘅抓取時間冇逐檔證明（first_seen 由 12-01 先開始記） |
| 全程速度 S2（`sb_full_time` → `full_time_speed.context_lookup`） | 只按賽事日期過濾，**冇查 `first_seen`**。10-19 可讀嘅事件入面，有 2,237／29,599 個係之後先收集 | 污染 `f_pace_figure_score`（S2 blend）同兩個底嘅 ability |
| 頭馬時間參考表 `AU_Speed_Reference.json` | 每晚重建，只按賽事日期過濾，冇首次可見日期 | 污染 ability |
| TabICL 混合分 | 特徵入面有 S2 | 混合底都受影響 |

- **近績穩定性：可以做。** 底層分（form、form_quality、performance_quality、consistency）冇用速度表。樹模型嘅輸入 Z 只有底層分同原始欄，b1 只係經 `init_score` 線性入去，所以樹模型冇辦法利用原始欄同受污染底分之間嘅交互作用。開跑前要做一項核對：數吓計分窗入面 `performance_quality` 行「Sportsbet 舊檔回填」嗰條路嘅佔比，照實報。
- **試閘備戰：可以做。** `trial_speed_score` 係用張卡上面嘅試閘 L600 計場內 z，冇參考表。
- **速度考驗背景：要等。** 佢嘅底層分 `f_pace_figure_score` 本身含 S2。樹模型可以重配呢個受污染嘅分，再同檔位、路程、馬匹數做交互，咁搵到嘅「訊號」可能就係洩漏本身。要先做 §7 時點修正：S2 事件要 `first_seen ≤ D`，冇 first_seen 嘅剔走；頭馬時間表要加首次可見日期；然後用 EXP-61 嘅 `replay_official` 重播。修好之後另開登記。今次照計入 Holm 分母，p 當 1。

## 對照底

- **純引擎底 A**：EXP-61 補齊嘅正式分（`au.*.csv`）。
- **混合底 M**：`aumix.*.csv`，凍結 blend，即係第 60 個賽日之後嗰 50 日。
- 輸入直接用 EXP-10 嗰 8 份表（5 份 au、3 份 aumix），開跑前對 `dim_confirm_20261226/SHA256SUMS`。11-24 之後嘅日子同任何賠率都唔入表。

## 臂（每個底各自計一套）

- **T0**：比重同底層分，交俾樹模型，唔加原始資料。即係 EXP-10 原問題入面「唔加」嗰邊。
- **T1**：T0 加晒呢個維度嘅原始欄。
- **逐條拆走（ablation）**：每組做兩個臂，T1−g（拆走呢組）同 T0+g（淨係加呢組）。
  - 近績穩定性分三組：`runs`（休息日數、休後第幾仗）、`upstat`（休後第 1／2／3 仗嘅場數同上名率）、`prize`（獎金變化）。
  - 試閘備戰分三組：`trial`（7 欄）、`runs`、`debut`（4 欄）。
  - `runs` 兩個維度共用，EXP-32 已經懷疑佢係同一個訊號計咗兩次。
- **比較**（全部用 `R.evaluate(..., version='v2', nnull=200)`）：
  - 功勞：T0→T1。依 §8，候選只可以攞 B1−B0 嗰份功勞。
  - 對純引擎底：A→T1。
  - 另報唔判：A→T0，即係樹模型重配底層分本身嘅得益，唔計落候選。
  - 拆解：(T1−g)→T1 同 T0→(T0+g)。

## 樣本同功效

- **純引擎底**：樹模型預測第 44 至 109 個賽日（66 日）。正式尺頭 20 日只做校準，所以計分約 46 日，大約 1.9k 場、1.9 萬匹次（推算）。
- **混合底**：aumix 只有 50 日，樹模型預測 30 日，正式尺只計到約 10 日。**呢個量唔到嘢**，所以混合底只睇方向，同 EXP-10 第 5 條一樣。
- **功效預估**：目標效應用 EXP-10 原問題嘅一半（扣「贏家詛咒」），即係近績穩定性每匹 0.0008、試閘備戰每匹 0.0012。換算公式係 g = √(2r(1−r)Δ / (c(1−c)))，r ≈ 0.3：

```
python3 docs/experiments/patches/au_dimpit_20261227/prep.py <EXP-10 輸入根> <OUT>
P=.agents/skills/shared_racing/scripts/power_precheck.py
python3 $P --platform au OUT/base_main.json --gap-pp 3.7 --coverage 0.5 --seeds 10   # 近績穩定性
python3 $P --platform au OUT/base_main.json --gap-pp 4.6 --coverage 0.2 --seeds 10
python3 $P --platform au OUT/base_main.json --gap-pp 4.5 --coverage 0.5 --seeds 10   # 試閘備戰
python3 $P --platform au OUT/base_main.json --gap-pp 5.6 --coverage 0.2 --seeds 10
python3 $P --platform au OUT/base_aumix.json --gap-pp 4.5 --coverage 0.5 --seeds 10  # 只報
```

- **點用功效結果**：以純引擎底為準，兩個覆蓋率取較高嗰個 PASS 率。
  - ≥ 80%：照開。
  - 50–80%：開，理由寫「EXP-10 已見訊號，目標已減半」。
  - < 50%：唔開，judge 加 `--skip=維度`，照計分母，p 當 1。
- 寫入記錄嘅「功效預估」一行。

## 判法（寫死）

0. **接線核對**：喺原表重建 EXP-10 嘅 T1−T0 同 T1−線性底，同印出嚟嘅 5 位小數比，差距要 ≤ 6e-6。唔對就停，唔判（例如 LightGBM 版本漂移），要修管線，唔准調參。
1. **主判，每條要齊過**：
   - T0→T1 正式尺 PASS。
   - A→T1 正式尺 PASS。PASS 即係 v2 原本三樣：CI 上界 < 0、AUC 下界 > −0.0015 而且 Gold、Good 點估計 > −1pp、好過 95% 洗牌 null。
   - Holm 校正 p < 0.05。p 取兩個比較入面較差嗰個 `p_dlogloss_ge0_boot`。
   - 混合底 T0→T1 同 A→T1 兩個 Δ 點估計都 < 0。
2. **Holm 分母 = 3**：近績穩定性、試閘備戰、速度考驗背景（p=1）。
3. **拆解（gatekeeping）**：主判過咗先拆，喺維度內再做 Holm（分母 3）。
   - 先睇「拆走」：(T1−g)→T1 PASS 而且校正 p < 0.05 嘅組就留。
   - 一組都冇嘅話，改睇「單加」T0→(T0+g)，同樣門檻。
   - 都冇就判「分唔開」，唔留。
   - 如果兩條都靠 `runs`，佢哋當同一個訊號，只入引擎一次。
4. 唔准換窗、換欄、換指標、換折去救。holdout 同賠率全程唔掂。

## 洩漏核對

逐組問「落注嗰刻拎唔拎得到」：

- `runs`：上仗日期早過今場。✓
- `upstat`：卡上面「1st Up」等統計。✓（抓取時間嘅限制同上面一樣）
- `prize`：今場獎金除上仗獎金。✓
- `trial`：試閘日期早過今場。✓
- `debut`：卡上面馬齡、性別、出賽次數。✓
- 場內平均同馬匹數用賽前全名單。✓

已知限制：正式尺嘅 dump 只放有名次嘅馬，同現行 au_eval 做法一樣，所以正式尺入面嘅場均用咗賽後篩選過嘅馬，所有臂都一樣。

## Colab 單切法

- 兩張單：`au-dimpit-stability`、`au-dimpit-preparation`。
- 每張單 input 8 份（≤ 20），每份 ≤ 10MB（prep 會驗大小同指紋）。
- 純 CPU，唔使 GPU。
- 估算：每張單 16 次樹模型（各約 10 秒）加 18 次正式尺（200 次洗牌，各約 30 秒），約 15–20 分鐘，CU 估 ≤ 0.1／單。timeout 設 5400 秒。

## 過關之後點接正式引擎

1. 將留低嗰組寫成一個固定形式嘅引擎 leaf 或者 overlay，例如休後第 1／2 仗收縮上名率差 × k，k 用 walk-forward fit。另開登記。
2. 走 §8 四臂：`au_dump_engine_leaves.py` 加 `au_logloss_ruler.py` v2；`market_ruler.py --price sp/bsp/early`，m3 要求 gap_change ≤ 0；再喺 EXP-61 混合重播入面重判。
3. 之後用 11-24 起未睇過嘅賽事 forward 確認，或者行「試上線＋forward 撤回監察」，由 Kelvin 拍板。

## 咩情況放低

- 功效 < 50%。
- 主判四條任何一條唔過。
- 拆解分唔開。
- 混合底方向相反。
- 接線核對唔過：唔判，修好管線先重跑，唔係放低，但亦唔准調參。

將來有咗時點修正後嘅底，重跑近績穩定性同試閘備戰只做敏感度報告，唔改呢次判決。

## 功效預估（12-27 跑，未睇任何實驗結果）

| 維度 | 覆蓋 50% | 覆蓋 20% | 決定 |
|---|---|---|---|
| 近績穩定性 | 50% | 80% | 照開 |
| 試閘備戰 | 90% | 80% | 照開 |

合成訊號同模型無關，係近似上限；真訊號重疊會更低。混合底 `aumix` 計分日太少，只睇方向，冇另跑功效。
「D11」＝EXP-20261224-61 凍結混合分，已核實。輸入夾：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-dimpit-20261227`。

## 結果摘要（2026-12-27 補記）

| 維度 | 純引擎底 Δlog-loss [95% CI] | 混合底 Δlog-loss [95% CI] | 判決 |
|---|---|---|---|
| **試閘備戰**（`preparation`） | **−0.00486 [−0.00636, −0.00352]** | **−0.00287 [−0.00499, −0.00088]** | **PASS（值得砌入引擎，見衍生候選登記稿）** |
| **近績穩定性**（`stability`） | 待貼明細 | 待貼明細 | **放低** |
| 速度考驗背景（`pace_perf`） | 唔開（等時點修正） | 唔開 | 照計 Holm 分母（p=1） |

> 註：Colab 輸出明細（`~/WongChoiData/WongChoiControl/colab_queue/{results,judges}/au-dimpit-20261227-*`）喺寫手工作區以外，未讀取；請總指揮跑：
> `python3 docs/experiments/patches/au_dimpit_candidates_20261228/summarize_dimpit_01.py ~/WongChoiData/WongChoiControl/colab_queue/results/au-dimpit-20261227-*/dimpit.json`
> 補齊 `T0→T1`、`A→T0`、逐組拆走（`trial`／`runs`／`debut`）、AUC、Gold、Good、Holm 校正 p。
> 樹模型唔直接入引擎；可解釋引擎候選（連同人造地 S1）已寫喺開關預設關嘅 `au_racing_engine/prep_candidates.py`，待總指揮全量重評。
