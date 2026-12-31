# EXP-20261231-02：NBA 對手實力、對位防守、正選／後備、進階本人數據（Colab，預先登記）

狀態：**預先登記稿（第二版，2026-12-31 覆核 FIX 後修正）**：未砌表、未跑功效、未封存、未開 Colab、未見任何結果。開跑前要做完下面「封存」。
來源：Kelvin 2026-12-31：「the model does not reflect the change in stats base on the opponents's offensive / defensive ability… strong defensive team… strong defensive player… very strong rebound team versus weak rebounding team can have a massive difference in rebound. Also whether the player starts or play from bench could makes differences. run some ML on colab on the advanced stats, with all available stats including the advanced ones」
同組：EXP-20261231-01（隊友缺陣份額，p-nbavac）。程式：`docs/experiments/patches/nba_opp_adv_20261231/`。

## 1. 已經有咩、未有咩

現行新底（`nba_engine/new_base.py`，EXP-20261224-47 嗰 102 欄）**已經有**對手同正選資訊，唔係「完全冇計」：
- 對手：`z_opp_f_*`（S 公式嘅對手讓出系數）、`z_opp_l5_*`（近 5 場讓出）、`z_opp_pos_*`（按位置讓出）、`z_pace_opp*`（對手節奏、進攻、防守效率）。
- 正選：`z_minutes_start1／start5／startall`（上場、近 5 場、今季正選比例）；使用率 `z_usage_level／l5／last`。

**未有**（今次驗）：
- 全部對手欄都係「讓出幾多個」（計數）或者效率，**冇真正比率**：冇籃板率（要知機會數）、冇 eFG／罰球率／三分份額讓出、冇失誤逼出率，亦冇「本隊 × 對手」嘅對位合成（強籃板隊對弱籃板隊）。
- 冇對位**球員**：冇對手同位置主力嘅防守代理、冇佢缺陣、冇佢上場／唔上場時對手讓出之差。
- 冇正選／後備**分拆**：只知「通常係咪正選」，唔知「做正選時每分鐘幾多、做後備時幾多」。
- 冇按回合／機會正規化嘅本人進階數據：真實命中率、防守籃板率、助攻率、失誤率、真正使用率。

背景（**只係背景，唔用嚟定功效**，功效見 §6）：EXP-20261225-01／-26-02 逐球「對手防守」「機會」組增量 +0.00003 未證實，「輪換」+0.00022、「出手來源」+0.00011 證實；逐球欄冇入正式新底。

## 2. 假設同臂

每臂都係新底 102 欄**加**呢組，同一批行、同一模型、同一參數同種子重練，對同一張單重練嘅 base 比。

| 臂 | 欄（前綴） | 數目 | 內容（全部嚴格賽前；比率 = 分子總和 ÷ 分母總和，再收縮） |
|---|---|---:|---|
| **O 對手實力** | `z_rate_tm_*`、`z_opp_tr_*`、`z_opp_mx_*` | 32 | 本隊／對手當季：進攻籃板率 OREB/(OREB+對手 DREB)、防守籃板率、eFG、罰球率 FTA/FGA、三分出手份額 FG3A/FGA、失誤率 TOV/回合、投失數 (FGA−FGM+.44·罰失)/回合、助攻率 AST/FGM；對手**讓出** eFG／罰球率／三分份額／助攻率、**逼出**失誤率、逼出投失；對手近 10 場籃板率。對位：賠率比（log5）合成本隊 × 對手讓出 ÷ 聯盟（OREB%、DREB%、eFG、三分份額、助攻）、乘比（罰球率、失誤、兩邊籃板機會），預計球隊籃板／100 回合，同埋**本人預計籃板／100 回合 ÷ 本人平時**（`z_opp_mx_prebr`）。球隊向聯盟收縮 8 場；當季聯盟 < 200 隊場用上季 |
| **D 對位防守** | `z_opp_dv_*` | 14 | 對手近 10 場同位置（G／F／C）平均分鐘最多嘅主力（≥10 分鐘），**而且佢最近一場係代表呢個對手**（已轉走嘅唔當主力、唔當缺陣）：抄截率、封阻率、防守籃板率、每 36 分鐘犯規、平均分鐘、上一場缺陣；佢上場 vs 唔上場（只計佢加入之後）對手每回合讓出四項之差 ÷ 聯盟，按唔上場場數收縮（8 場一半）；對手防守核心（≥20 分鐘）指數同上一場缺陣；對手同位置上一場缺陣分鐘；搵唔到主力旗 |
| **B 正選／後備（賽前估）** | `z_minutes_sb_*`、`z_rate_sb_*` | 18 | 本人做正選／後備時嘅平均分鐘（向自己整體收縮 3 場）同四項每分鐘（向自己整體收縮 120 分鐘）；今季正選、後備場數；今場正選機會（近況半衰期 3 場，先驗 0.5 當 1 場）；按機會加權嘅預計分鐘同四項預計數 |
| **A 進階本人** | `z_usage_adv*`、`z_rate_adv_*` | 15 | 使用率、真實命中率、進攻／防守籃板率、助攻率、失誤率、三分出手份額、罰球率、抄截率、封阻率；指數衰減（半衰期 25 場，最多 100 場）同近 10 場；向同位置聯盟收縮 5 場 |
| K 已知正選（上限，只報） | `z_minutes_sbknown`、`z_minutes_sbk_exp`、`z_rate_sbk_exp_*` | 6 | 今場真正選旗同用佢代替賽前機會嘅預計值。唔係賽前可知，**唔准用嚟支持上線**；**只入 known 嗰張單嘅歷史上載檔，final 上載檔（連 2027 dev 檔）冇 K 欄** |
| **all** | O＋D＋B＋A | 79 | 合併臂 |
| no_O／no_D／no_B／no_A | all 拿走一組 | — | ablation（只報；all 開咗先跑） |
| known | all＋K | 85 | 上限（只報；all 開咗先跑） |

指數衰減、收縮量、窗口、門檻全部寫死喺 `build.py` 頂，跑之前定，唔准睇結果再調。

## 3. 數據

- 來源：hoopR／sportsdataverse 公開 ESPN 球員逐場 box（同 EXP-47 同一份，外置碟 `WongChoi-Archive/research/nba-hoopr-20261224/player`）。冇賠率、冇讓分、冇盤口。
- **得分核對（一定做，唔准無聲跳過）**：`--team` 必填；本季同上季嘅 team box 缺檔或者缺 `team_score` 就停。球員得分加埋 ≠ 球隊得分嘅場成場唔入歷史；多過 2%（最少 3 場）就停，**閘唔放寬**。`build.py` 逐季印「核咗 N／N 場、對唔到 M 場」，冇核嘅季唔會印成「0 場對唔到」。
- **季份（FIRST）**：獨立覆核實讀 2019 季 1,311 場有 27 場（2.06%）對唔到（例如 `401070216`：21 隊球員合計 129 分、team box 121 分），上游原因未確定（範圍外，見 §12）。所以**唔砌 2019／2020 特徵季**；特徵季 = FIRST 至 2026，FIRST 由 `scorecheck.py` 按預先寫死規則定：**最早嘅 Y ≥ 2021，令 Y−1 至 2027 每季原始 box 都過 2% 閘**（Y−1 只做歷史同先驗，一樣要過閘）。預期 FIRST = 2021（要 2020 過閘，未核實）；如果係 2022，測試季得 2024–2026 三季；2021、2022 都唔得就停，返總指揮。
- 每季讀本季同上季。season_type 2／3、MIN > 0、兩隊都係 1–30 號（剔全明星／表演隊）。
- **嚴格賽前**：同一日全部賽事計完先入歷史；今場只用邊隊、對邊隊、日期、本人位置（有往績用最近一場位置）。
- **美國比賽日 vs 悉尼留底日**：hoopR 係美國日 d；留底日（`dev_inventory.NBA_HOLDOUT_DAYS`：10-29、11-01、11-02、11-03）同 dev 截止（2026-12-01）係悉尼日。**d 本身同翌日悉尼日 d+1 任何一個係留底日就剔，d+1 > 2026-11-30 都剔**（同 `nba_engine_audit_20261226/measure.py:84–90` 一樣），一載入就剷，連歷史都唔入。即係 2026-27 季美國日 10-28、10-29、10-31、11-01、11-02、11-03、11-30 全部唔用（`build.us_day_ok`，`build.check_repo()` 對 `dev_inventory`）。`pack.py` 對新底 2027 表用同一條規則；`profit_pair.py` 對悉尼日盤口行用對應規則（悉尼日同前一日美國日都唔係留底日）。今次冇讀留底實際內容。注意：新底 build27 當年將留底日當已完場往績用（K252 先例）；新欄唔用，所以 2027 行兩邊歷史範圍唔完全一樣，只影響 final／盈利尺。
- 行：`build.py` 出所有合資格球員場次（新底樣本嘅超集），`pack.py` 用 game_id＋player_id 左接 EXP-47 表（外置碟 `scratch/nba-model-20261224/table/`，已核實），一行都唔准接唔到。
- **訓練季要連續齊全先准打包**：FIRST 至 2026 每季 feat／label／adv 三個檔都要有，缺一季 `pack.py` 就停；建表迴圈遇錯即停。上載檔放唔落 18 個歷史檔亦停，唔再剷最舊季。
- 上載上限：每檔解壓 < 9.9 MB、每張單 ≤ 20 檔（歷史 ≤ 18、2027 dev ≤ 2）。base 同所有臂用同一批行重練；絕對水平會差過正式新底（訓練季少咗）—— 今次量嘅係增量。
- 洩漏核對：`leak.py` 將截止日（2025-02-05、2026-02-05）當日及之後所有數字亂洗重計，截止日或之前每格要一樣；合成測試見 `test_opp_adv.py`。

## 4. 模型（照 EXP-47／-26-02，唔改）

XGBoost 兩段式（上場時間 12 格 softprob × 每分鐘 Poisson，起點 = S）＋直接式（Poisson，起點 = S，負二項），各一半；
`eta .04、depth 6、min_child_weight 60、subsample .7、colsample .5、lambda 5、seed 47、max_bin 128`，上場時間 `eta .06、600 輪`；早停 40。
逐季向前：**測試季 t ∈ {FIRST+2 … 2026}**（FIRST = 2021 即 2023–2026 四季），t−2 或之前訓練、t−1 揀樹數同校準，再用 t−1 或之前重訓。三條線 = 重新校準 S 預計 × 0.7／1.0／1.3（各臂同一條線）。

單（`pack.py` 按 power.json 自動分；每張自己重練 base，判官印各單 base 差）：
- 逐季向前單 j1、j2…：開咗嘅主判臂（FAMILY 次序 all、B、O、D、A）＋（all 開咗先加）no_O、no_D、no_B、no_A、known，每張最多 4 臂；known 喺最尾，嗰張單先用有 K 欄嘅上載檔。
- final：base＋開咗嘅主判臂（≤2025 訓練、2026 揀樹數同校準再重訓；對 2026-27 dev 日出完整分佈 → 本機盈利尺）。冇 K 欄。

## 5. 判決（`judge.py`，出結果前封存；最尾一行「判決：…」）

**主判家族（功效之前寫死，之後唔准縮細）= {all, B, O, D, A}，Holm，家族大細 5。** 功效 < 50% 冇開單獨訓練嘅臂當 p = 1。
指標 = 每項目大細機率 log-loss（三條線平均），臂 − 同單 base；比賽日 cluster bootstrap 10,000 次，seed 20261231。
- **過關**：Holm 後單邊 p < 0.05、點估計 < 0、測試季（n 季）至少 n−1 季 < 0（四季即至少三季）、四項冇一項 95% CI 成段 > 0、冇一項點估計 > +0.0005。
- **明顯變差**：95% CI 下界 > 0 → `判決：REJECT（明顯變差）`。
- 其餘 → `判決：樣本分唔到`。有一臂過關 → `判決：值得再驗`（優先）。
- 次要（只報）：平均值 MAE、成個分佈 nll、上場時間 MAE；對手籃板實力（對手 OREB%+DREB%）每季頭尾兩成、對位籃板比 `z_opp_mx_prebr` 頭尾兩成（全部項目同淨籃板）；正選轉換（今場正選 ≠ 上場，要 known 單）子集；逐組拿走同 known（上限）。
- 判官用 `{result:<單號>}`／`{result}` 登記，由 `colab_followup` 解析成功嗰個 attempt（重試留低幾份都唔會撈錯）；資料夾入面多過一個 `pred.csv.gz` 就拒判。
- holdout：唔讀、唔判。過關亦唔改正式推介、唔改引擎；要用未見過嘅 12 月同正式機率／盤口確認，再問 Kelvin。

**盈利尺（本機，只報，唔係閘）**：final 單 → `profit_pair.py npz --id`（自動攞成功 attempt）拆臂 → 現有 `nba_model_profit_20261224/lines.py` 逐臂砌 dev 盤口表（悉尼 2026-10-21 至 11-30）→ `profit_pair.py compare`。盤口行剔悉尼留底日，**亦剔前一日美國日係留底日嘅悉尼日（10-30、11-04）**。
**口徑（同正式 `nba_model_profit_20261224/profit.py:72–77` 一致）：揀邊同 EV ≥ 2% 揀注一律用逐日向前「市場＋模型」混合機率（只用較早日子擬合，頭 10 日只訓練）；原始模型機率 m 只用嚟報「原始 m 對去水價 log-loss」，唔用嚟揀注。** 報：原始 m 對去水價 log-loss 差、混合對淨市場 log-loss 差、揀邊命中率、EV ≥ 2% 注數／命中／ROI 連日 bootstrap CI、臂 − base 配對差。**賠率同盤口只喺本機，唔入任何 Colab 包。**

## 6. 功效（`power.py`，開 Colab 之前跑；唔准用相鄰實驗推測）

- 資料：EXP-47 樣本外預測 `pred.csv.gz`（405,916 行；`game_id player_id date season stat y l0..l2 p0_avg..`），season ≥ FIRST 嘅全部行，用 game_id＋player_id 接 `adv.{season}.csv`。**一行接唔到、日期或季對唔上、新欄有缺值就停**（代理要配齊 100% 行）。
- 逐季向前線性代理：測試季同 §4 一樣（FIRST+2 至 2026），用 season < t 嘅行擬合；逐項各自一條邏輯迴歸、三條線疊埋：base = `1 + logit(p_j_avg)`；臂 = base ＋ 嗰組新欄（訓練季 0.5%／99.5% 截尾再標準化，新欄 ridge λ = 1）。Δll = 臂 − base 大細 log-loss（三線平均，截 [1e-4, 1−1e-4]）。組 = O、D、B、A、all；K 唔計。
- SE：按比賽日 cluster bootstrap 2,000 次（seed 20261231）。
- Holm 功效：家族五臂（同 §5）；真實改善當代理點估計、SE 當代理 SE，五臂獨立常態模擬 200,000 次（seed 20261231），計嗰臂 Holm 後（單邊 α 0.05）拒絕嘅比例。
- **功效 < 50% 嘅臂唔開單獨訓練**，判官當 p = 1；all < 50% 就唔跑逐組拿走同 known；五臂全部 < 50% 就唔開 Colab，記錄寫「功效不足，未開」。
- 限制：代理係線性、建喺 EXP-47 機率之上，唔係同一個 XGBoost；只計 Holm 顯著，唔計逐季、逐項條件，所以係上限式估計。power.json 要封存。

## 7. 唔准做

唔准事後改組別、加減欄、換指標、換線、換收縮量、縮細主判家族、改 FIRST 規則或者功效門檻；唔准放寬 2% 閘；唔准用 holdout；唔准將 known 當賽前資訊；唔准因為 O 子集靚就話「O 過關」；過關唔自動改推介。

## 8. 同 EXP-20261231-01 對接

- key：`game_id`＋`player_id`（ESPN 數字），同新底、EXP-01 一樣；`build.py` 出新底超集，接得到 EXP-01 嘅任何行。
- 欄名唔可以撞：今次前綴 `z_rate_tm_`、`z_opp_tr_`、`z_opp_mx_`、`z_opp_dv_`、`z_minutes_sb*`、`z_rate_sb*`、`z_usage_adv*`、`z_rate_adv_`。
- **要協調**：D 組有「對手」缺陣（`z_opp_dv_out／ancout／outmin`，用上一場代替，已轉走嘅唔計）；EXP-01 係「隊友」缺陣。跨單合併臂唔好重複計對手缺陣。
- 跨單合併臂要另開預先登記：用 `pack.py` 嘅 `merge()` 再接 EXP-01 表（同一批行），20 檔上限要重新計。

## 9. 總指揮要跑嘅指令（我冇行過任何一條）

喺 repo 根目錄、zsh 照貼。每一段睇完輸出、冇錯先貼下一段；迴圈遇錯即停。

```zsh
archive='/Volumes/Kelvin Hardisk 1/WongChoi-Archive'
py="$archive/scratch/nba-model-20261224/venv/bin/python"
P=docs/experiments/patches/nba_opp_adv_20261231
hoopr="$archive/research/nba-hoopr-20261224"
work="$archive/scratch/nba-oppadv-20261231"
base47="$archive/scratch/nba-model-20261224/table"
base27="$archive/scratch/nba-model-20261224/season27/feat.2027.csv"
pred47="$HOME/WongChoiData/WongChoiControl/colab_queue/results/nba-stat-model-20261224/attempt-1/pred.csv.gz"
ledger="$HOME/WongChoiData/NBA_Market_Eval/ledger"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
mkdir -p "$work"

# 0. 測試（系統 Python＋pytest；唔用外置碟 venv、唔讀 parquet）。要全部過；-rs 印 skip 原因，有 skip 就要靠第 6 步 SMOKE 補
python3 -m pytest -p no:cacheprovider -rs "$P/test_opp_adv.py" -q

# 1. 得分核對診斷 + 定 FIRST（唔改閘；印唔到 FIRST 就停，返總指揮）
"$py" -I "$P/scorecheck.py" --player "$hoopr/player" --team "$hoopr/team" --years 2019-2027 | tee "$work/scorecheck.txt"
FIRST=$(sed -n 's/^FIRST = \([0-9]*\).*/\1/p' "$work/scorecheck.txt"); echo "FIRST=$FIRST"

# 2. 砌新欄（FIRST 至 2027；遇錯即停）
for y in $(seq $FIRST 2027); do "$py" -I "$P/build.py" --player "$hoopr/player" --team "$hoopr/team" --year $y --out "$work/adv" || { echo "$y 季失敗：停"; break; }; done

# 3. 真數據洩漏核對（2025-02-05 屬 2025 季，2026-02-05 屬 2026 季）
for c in 2025-02-05 2026-02-05; do "$py" -I "$P/leak.py" --player "$hoopr/player" --team "$hoopr/team" --year ${c:0:4} --cut $c || { echo "$c 洩漏核對失敗：停"; break; }; done

# 4. 功效（EXP-47 樣本外預測；決定開邊幾臂）
"$py" -I "$P/power.py" --pred "$pred47" --adv "$work/adv" --first $FIRST --out "$work/power.json"

# 5. 打包（功效全部 < 50% 會停：唔開 Colab，記錄寫「功效不足，未開」）
"$py" -I "$P/pack.py" --base "$base47" --adv "$work/adv" --base27 "$base27" --adv27 "$work/adv/adv.2027.csv" \
  --power "$work/power.json" --first $FIRST --out "$work/pack"

# 6. 本機細跑（pack 出嘅腳本、40 棵樹、最尾測試季 4,000 行；唔判）
for f in "$work/pack/"inputs_*.txt; do
  j=${${f:t:r}#inputs_}; mkdir -p "$work/smoke/$j"
  while IFS= read -r x; do cp "$x" "$work/smoke/$j/"; done < "$f"
  SMOKE=1 XDEV=cpu NBA_ROOT="$work/smoke/$j" "$py" "$work/pack/$j.py" || { echo "$j SMOKE 失敗：停"; break; }
done
python3 "$work/pack/judge.py" --smoke "$work/smoke/"j<->/pred.csv.gz
#   要睇到：各臂真係唔同（新欄有郁分）、各單 base 一致、冇錯；final 有 pred27.npz

# 7. 封存：將下面輸出寫入「封存」並 commit（commit 之前唔好入隊）
shasum -a 256 "$work/pack/"*.py "$work/pack/"*.json "$work/pack/commands.txt" "$work/power.json" "$work/scorecheck.txt" "$P/"*.py

# 8. 入隊（Colab 開工目錄要乾淨）：第 1 行先登記判官（掛最尾一張逐季單，用 {result:單號} 等齊其他單），之後逐張入隊
sh -e "$work/pack/commands.txt"

# 9. 盈利尺（本機；final 完成先做；--id 自動攞成功 attempt）
python3 "$P/profit_pair.py" npz --id nba-oppadv-final-20261231 "$work/p27"
while IFS= read -r a; do
  "$py" docs/experiments/patches/nba_model_profit_20261224/lines.py "$work/p27/pred27_$a.npz" "$hoopr/player/player_box_2027.parquet" "$ledger" "$work/p27/lines_$a.csv" dev || { echo "$a 盤口表失敗：停"; exit 1; }
done < "$work/pack/final_arms.txt"
"$py" "$P/profit_pair.py" compare "$work/p27" "$work/pack/final_arms.txt"
```

## 10. Colab 用量估計

每臂每測試季估 0.1 T4 鐘、final 每臂 0.13 鐘（**未實測**；SMOKE 後按實際改 `pack.py` 嘅 `H_ARM_SEASON／H_ARM_FINAL`）。`pack.py` 按開咗嘅臂自動計 `--est-cu`（假設 ≈2 CU／鐘）。

| 功效結果（FIRST = 2021、四個測試季） | 單 | 估時（T4） | 估 CU |
|---|---|---:|---:|
| 五臂全開 | j1（base＋4）2.0 h、j2（base＋4）2.0 h、j3（base＋2）1.2 h、final（base＋5）0.8 h | 6.0 h | ≈ 12 |
| 只開 all、B | j1 2.0 h、j2（base＋3）1.6 h、final 0.4 h | 4.0 h | ≈ 8 |
| 只開 B | j1（base＋B）0.8 h、final 0.3 h | 1.1 h | ≈ 2 |
| 全部 < 50% | 唔開 | 0 | 0 |

## 11. 未核實假設

1. 2020 原始 box 過唔過 2% 閘（決定 FIRST = 2021 定 2022）。
2. hoopR `starter` 欄舊季齊唔齊（`build.py` 會印「啱啱 5 個正選嘅隊場」比例，< 95% 嗰季 B／K 組唔可信要寫低）。
3. 位置用 box 嘅 `athlete_position_abbreviation`，當佢一季內穩定；冇往績嘅人先用今場位置（同新底一樣）。
4. `feat.2027.csv` 路徑取自 EXP-47 K252 記錄；EXP-47 `pred.csv.gz` 路徑取自 EXP-20261228-04。
5. EXP-47 `pred.csv.gz` 嘅 `season` 同今次 adv 檔年份同一口徑（`power.py` 對唔上會停）。
6. T4 時間同每鐘 CU；Colab 已裝 xgboost 同 EXP-47 同版本（`pip=[]`）；GPU hist 同種子各單 base 一致（judge 會印差，唔一致都照用同單 base 配對比）。
7. 系統 Python 有 pandas、numpy、pytest；冇 scipy 時兩個整合測試會 skip（訓練→判官、盈利尺），要靠第 6 步 SMOKE 補。
8. 功效代理係線性上限式估計（見 §6）。
9. 「投失數 + 0.44 × 罰失」當籃板機會、0.44 罰球回合系數，係常用近似，冇用逐球核。
10. 對手主力「上一場缺陣」只係賽前代理；今場真缺陣要到臨場先知，今次唔用。

## 12. 第二版修正記錄（2026-12-31 獨立覆核 FIX → 總指揮裁定）

- 甲 1（2019 建表失敗）：唔放寬 2% 閘；唔砌 2019／2020 特徵季，FIRST 規則見 §3；新增 `scorecheck.py` 逐場列差異（過濾前後球員得分、team_score、過濾走行、重複行、PTS 對唔對、兩隊互換）幫手查上游。上游原因未確定（乙，範圍外）。
- 甲 2（美國日 vs 悉尼留底日）：`build.us_day_ok` 同時核美國日同翌日悉尼日，`pack.py`、`profit_pair.py` 同一口徑；final 上載檔冇 K 欄（K 只入 known 單）。測試核 10-28、10-31、11-30 被剔，同 `measure.py` 規則逐日一致，同真守門 `colab_queue.apply_domain` 接受。
- 甲 3（轉隊測試必紅）：測試改用正式收縮參數；`z_opp_mx_preb` 本隊率 0 時當冇調整（正式參數下唔會出現）。
- 甲 4（已轉走球員當舊隊主力）：D 組只計最近一場代表該隊嘅球員；轉隊測試加核對手主力身份、缺陣分鐘。
- 甲 5（打包靜靜漏季）：FIRST 至 2026 每季三個檔都要有；放唔落唔剷季直接停；指令迴圈遇錯即停。
- 甲 6（得分核對無聲失效）：`--team` 必填、缺檔缺欄即停、逐季印核咗幾多場。
- 甲 7（判官登記）：用 `{result:單號}`／`{result}`，由 `pack.py` 自動寫登記指令（第 1 行，入隊之前）；盈利尺 `npz --id` 自動攞成功 attempt，唔再寫死 `attempt-1`。
- 丙：功效改用 `power.py`（§6），刪除相鄰實驗推測表；主判家族擴闊並寫死為五臂；盈利尺揀注口徑寫明用混合機率；測試加真守門（冇後備抄本）、打包、訓練→判官、盈利尺、功效整合測試。
- 測試季由 2022–2026 改為 FIRST+2 至 2026（因為唔砌 2019／2020），季數條件改「n 季至少 n−1 季」。

## 封存（開跑前填）

- FIRST 同 `scorecheck.txt` 摘要：
- `power.json` sha256 同五臂 Δll／SE／功效、開咗邊幾臂：
- `build.py`、`scorecheck.py`、`power.py`、`pack.py`、`leak.py`、`profit_pair.py` sha256：
- `train.py`（模板）、`judge.py`（模板）sha256：
- `pack/` 各單 `.py`、`.json`、`judge.py`（已填）、`commands.txt` sha256：
- `pack/manifest.json`（季、測試季、行數、欄數、2027 日子、單同臂）：
- 洩漏核對輸出：
- SMOKE 輸出摘要：

## 結果

（未跑）

## 結果（2026-12-31）：功效不足，五臂未開 Colab
- 全部 405,916 行配齊；功效代理 O 0%、D 0%、B 0%、A 2%、合併 0%（`measure/power.txt`）。代理 2023 只得一季訓練，O／合併有明顯過度擬合，所以呢個只係「冇證據值得開」，唔係證明冇用。
- 直接量現行新底偏差（描述，EXP-47 2022–2026 樣本外預測，未做多重比較）：
  - 對手籃板五等分：實際 6.24 至 6.35 個，模型偏差最大 −0.08 個。對手防守五等分：得分偏差 −0.13 至 0.00。即係對手平均影響細，而且大致已計入。
  - 今場角色對上一場：後備→正選 得分 +3.10、籃板 +1.44；正選→後備 −2.61、−1.23；五季全部同向。今場正選係賽後資料，呢個係上限。
- 前一晚陣容表（466 隊場）只估中 26／192 個後備→正選；比賽朝早 38／192。
- 11 月真盤口 25 日（剔四個留底日）最後捕捉價（中位開場前 60 分鐘）：後備→正選買大 331 注 +13.1% [+2.8%, +23.7%]；正選→後備買細 314 注 +8.2% [−3.9%, +20.2%]；正選不變買大 5,905 注 −6.2%。角色係賽後先知，唔可以當成可落注成績。
- 第一次計盤口誤用帳本 `line`（向上取整）做盤口線，大盤過線率得 39.6%，發現後改用 `ou_line`；以上係改正後數字。

判決：樣本分唔到（功效不足，未開）。下一步係 I552：正選名單幾時先知、公布後仲有冇價。
