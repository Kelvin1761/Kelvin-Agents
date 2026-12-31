# EXP-20261231-01：NBA 隊友缺陣——21:00 名單版預計空出份額（第二版；新底逐季重訓）

狀態（2026-12-31 更新）：**主判 p1 過關**（模擬名單；L − base −0.00111 [−0.00130,−0.00093]，Holm p 0.0005；未同莊家比）；真名單核對 −0.00052 [−0.00134,+0.00025] 樣本分唔到、冇明顯變差。
決定：試上線（K249），開關 `WC_NBA_ABSENCE_BASE` 預設開、設 0 即退回現行新底；撤回監察由 2027-01-01 起計 60 賽日。
第二版預先登記同封存見下文（功效預估 L 100%，`power_v2.txt`）。
第一版四個主判臂（V／W／N／S）功效代理全部 0%，**按登記規則唔開**（見「第一版」）。
來源：Kelvin 12-31「大細唔中唔係唔好彩，而係冇反映隊友受傷令球員使用率同上場時間增加、近期手風」。
程式：`docs/experiments/patches/nba_absence_share_20261231/`（`build.py`、`train.py`、`judge.py`、`power.py`、`export_list_2100.py`、
`known_list_2100.py`、`test_absence.py`；第一版功效輸出 `power.txt`）。
~~唔改正式引擎、唔改入分~~（研究階段嘅限制；p1 過關後按 Kelvin 12-28 原則接正式、開關預設開，見文末「上線前登記」）。

## 起因（只用嚟出假設，唔係證據）
公牛 Nic Claxton 籃板 7.5，正式模型估 61.5% 細，實際 12 板（28 分鐘）。內線隊友 Jalen Smith（場均約 7–8 板、25 分鐘）12-18 之後缺陣，
Claxton 之後五場 4、9、9、15、10 板。單一個案。呢段日子喺 12 月（Colab dev 截止 2026-11-30 之後、亦唔喺盈利尺 dev 窗），**本實驗冇用到**。

## 第一版（已完，唔開）
總指揮實跑（事實）：11 條合成測試過；22 季全部砌到表；2025-02-05 洩漏測試過；`power.py` 405,916 行全部配齊（`power.txt`）：

| 臂 | 代理 Δll | 功效 | 處理 |
|---|---|---|---|
| V 按項目空出份額（上一場缺陣） | +0.000092 | 0% | 唔開 |
| W 有無隊友分拆 | +0.000008 | 0% | 唔開 |
| N 新近缺陣 | +0.000019 | 0% | 唔開 |
| S 近期手風 | +0.000146 | 0% | 唔開 |
| UB 今場真正缺陣（只報） | −0.001182 | 100% | 只報 |

解讀：「靠上一場缺陣」嗰類資料新底（`z_minutes_vacated`／`vacpos`）已經食晒，純手風亦冇用；有價值嘅係**今場邊個缺陣**。
V／W／N／S 欄仍然喺 `absence.<年>.csv` 照砌（W 已按覆核修正），但唔上載、唔訓練、唔判。

## 改版原因（未見任何模型結果）
1. `known_list_2100.py` 量咗正式 21:00 封存快照嘅傷停名單（221 場（434 份快照，入表 221 場）、美國日 2026-11-04 至 12-07；隊友近十場平均 ≥12 分鐘、至少 3 場；
   **只睇有冇上陣同名單狀態，冇睇任何盤口或者數據結果**）：

   | 上一場 | 21:00 名單 | 今場缺陣 | 今場上陣 | P(今場缺陣) |
   |---|---|---|---|---|
   | 缺陣 | Out | 308 | 44 | 0.875 |
   | 缺陣 | DTD | 36 | 62 | 0.367 |
   | 缺陣 | 冇列 | 99 | 151 | 0.396 |
   | 有打 | Out | 44 | 1 | 0.978 |
   | 有打 | DTD | 56 | 82 | 0.406 |
   | 有打 | 冇列 | 199 | 3,626 | 0.052 |

2. 新底 `z_minutes_vacated`／`vacpos` 當「上一場缺陣＝今場缺陣」，但上一場缺陣嘅人 **36.7%（257/700）今場返咗嚟**；而賽前 21:00 名單分得開好多。
3. `vacpos` 只認 G／F／C 完全相同：公牛 Jalen Smith（F）缺陣時 Nic Claxton（C）嗰格係 0。
4. 誠實披露：L 係睇完第一版功效代理（用咗 2023–2026 賽果；UB 100%）先設計，所以 L 喺同一批 dev 季嘅 p 值**唔係完全乾淨嘅確認**；
   乾淨嘅確認係 2026-27 真名單版盈利尺同之後未睇過嘅日子。

## 假設
- **L（主判）21:00 名單版預計空出份額**：每名主力隊友 P(今場缺陣｜上一場有冇打, 21:00 名單狀態)（上表六格）× 佢平時數據，
  模型就知道「預計空出幾多分鐘、邊組（大個／細個）、邊類數據」，而且返嚟嘅隊友會令份額減返。
- **L1（只報）**：只有分鐘總數同組別，冇項目份額、冇變化項 → 量項目份額本身值幾多。
- **L2（只報）**：冇名單，仍然「上一場缺陣＝今場缺陣」，只係位置改 F/C 合組 → 量淨係修正位置口徑值幾多。
- **UB（只報）**：今場真缺陣（賽後先知），答「名單完全準最多值幾多」。

## 新欄（上載 43 欄；欄名合 `colab_queue` NBA 守門 `z_(rate|minutes|usage)_…`，冇價／盤口字）
主力定義照舊：本季幫呢隊**自己最近 10 次上陣**（最少 3 次）平均 ≥12 分鐘，而且之後冇幫第二隊打過。每人平時數據 = 嗰幾次上陣平均；
球隊分母 = 球隊最近 10 場每場合計。p_a = P_OUT[上一場缺陣?, 名單狀態]；組別 G = 細個（sml），F／C = 大個（big）；grp = 本人所屬組。

| 臂 | 欄（數目） | 定義 |
|---|---|---|
| L1 ⊂ L | `z_minutes_lvacn`、`z_minutes_lvac`、`z_minutes_lvacbig`、`z_minutes_lvacsml`、`z_minutes_lvacgrp`（5） | Σ p_a；Σ p_a·分鐘_a（全部／大個／細個／本人組） |
| L | 上面 5 欄＋`z_usage_lvac_{pts,reb,oreb,dreb,ast,fg3a,load}`、`z_usage_lvacgrp_{同 7 項}`（14） | Σ p_a·每場數據_a ÷ 球隊每場合計；load = FGA + 0.44·FTA + TOV（使用率） |
| L | `z_minutes_ldelta`、`z_minutes_ldeltagrp`、`z_usage_ldelta_{pts,reb,ast,load}`（6） | 變化項：Σ (p_a − 1{上一場缺陣}) × 數據_a；返嚟嘅隊友 p < 1 → 負 |
| L2 | `z_minutes_gvacn`、`z_minutes_gvac`、`z_minutes_gvacbig`、`z_minutes_gvacsml`、`z_minutes_gvacgrp`（5） | 同 L1，但 p_a = 1{上一場缺陣}（冇名單） |
| UB | `z_usage_vacub_{7 項}`、`z_minutes_vacubn`、`z_minutes_vacub12`、`z_usage_vacubnew_{pts,reb,ast,load}`（13） | 同第一版：今場真冇上陣 |

L 共 25 欄。L1、L2、UB 同 L 一樣係「新底 102 欄＋該臂欄」。

## 模擬名單（訓練同測試季）
歷史冇 21:00 名單，所以 2003–2026 每一季**都用模擬**：
- 每個主力隊友 a、每場 g：由今場真相（a 有冇上陣）同上一場狀態，用上表同一欄（今場缺陣或者上陣）按行比例得
  P(名單狀態｜今場真相, 上一場狀態)，例：今場缺陣＋上一場缺陣 → Out 308/443、DTD 36/443、冇列 99/443。
- 抽法：`sha256("20261231|game_id|athlete_id")` 頭 8 byte → [0,1) 均勻數 → 按上面機率揀（`build.draw_status`）。
  同一球員同一場永遠同一個狀態（唔理係邊個隊友嗰行、唔理行次序），重跑一樣。
- 再用 P_OUT[上一場, 抽到嘅狀態] 砌 L 欄。即係模型學到嘅「名單有幾準」= 上表嘅準確度。
- **呢個係用今場真相去模擬賽前資料**：唔係洩漏（模型睇唔到真相本身，只係睇到一個按實測名單準確度加咗雜訊嘅版本，賽前真名單有同樣資訊），
  但準確度完全靠上表。限制：
  1. 表只得 221 場（434 份快照，入表 221 場）、2026-27 開季頭五個星期；季尾輪休、季後賽、舊年代（傷停公佈規則唔同）嘅名單準確度可能唔同，模型學到嘅強度就會錯。
  2. 細格樣本少（上一場有打＋Out 只得 45 人、上一場缺陣＋DTD 98 人）。
  3. **獨立抽樣**：每個 (場, 球員) 獨立抽。真名單入面同隊同場會一齊出（背靠背一次過休幾個主力、全隊報 DTD），
     同一球員連續幾場狀態亦高度相關（Out 會一直 Out）；模擬只透過「今場真相＋上一場狀態」保留咗部分相關。
  4. 只按（今場真相、上一場）分格：冇分球星／角色、缺陣場數、開賽時間；球星較多被列名，模擬會撈勻。
  5. 表嘅隊友定義（球隊最近十場入面）同 build.py 主力定義（自己最近十次上陣）唔完全一樣：長期傷缺嘅人喺 build.py 仍係主力，
     但喺量表時已經跌出；佢哋差唔多全部落「上一場缺陣＋Out」格（P 0.875），可能低估長傷嘅缺陣機會。
  6. 表嘅日子（11-04 至 12-07）同盈利尺 dev 窗（10-21 至 11-30）重疊，亦掂到 12 月確認段頭一個星期：表只用咗上陣／名單狀態，
     冇盤口冇數據，但嚴格嚟講盈利尺嘅 P_OUT 係同期量出嚟；**將來開 12 月確認段要由 12-08 起，或者另行登記**。
  7. 21:00 名單唔係最終名單；export 對名（nk 正規化）有機會漏對，數量會印出嚟。

## 時點
- L：主力名單同平時數據只用嗰日之前嘅賽事；上一場狀態 = 球隊上一場 box；名單狀態訓練季模擬（用今場上陣名單）、2026-27 用真 21:00 名單。
  **唔睇今場任何數據**（分鐘、得分等）。
- L2、V、W、N、S：只用上一場；完全唔睇今場名單。UB：今場名單（只報）。
- 同日賽事全部計完先入歷史。洩漏測試（嗰日及之後數據亂改、之後剷兩成行）照做：L 同 UB 一樣只睇今場上陣名單，名單冇郁，所以嗰日或之前一格都唔准變。

## 數據同切法（照現有，唔掂 holdout）
- 行：同新底訓練表（`scratch/nba-model-20261224/table/feat.<年>.csv`）**逐行一樣**；`build.py --keys` 少一行都拋錯。2026-27 季唔上載。
- 上載 20 檔、每檔解壓 <10 MB（EXP-47 `pack.py` 原封不動，由新到舊，放唔落嘅最舊季唔要）。第二版只上載 43 欄（第一版要 56 欄），
  所以每行細啲、早期季份留多啲；實際由邊季起要睇 pack.py 印出（未核實）。**兩邊臂同一批行重訓**。
- 逐季向前：測試季 2022–2026；t-2 或之前訓練、t-1 揀樹數同校準、t-1 或之前重訓。參數、種子 47、12 格分鐘、兩段式＋直接式各半、
  三條線（重新校準 S × 0.7／1.0／1.3）全部照 EXP-47。
- holdout：`dev_inventory.NBA_HOLDOUT_DAYS` 四日、Colab 截止 2026-11-30；12 月確認段唔用。

## 判決（`judge.py`，入隊前封存）
- **Holm 家族 = {L}，預先固定**（`judge.FAMILY`）。訓練清單（`P1_ARMS`／`P2_ARMS`）同校正家族分開；家族入面冇訓練到嘅臂當 p = 1，
  **唔准睇完任何結果（包括功效代理）之後縮細**；L1／L2／UB 唔入家族。
- **主判（p1 單：base、L 同一張單、同一個 base 配對）**：L − base 嘅過盤 log-loss（三條線平均，p 截 [1e-4, 1−1e-4]），
  按比賽日 bootstrap 2,000 次（seed 20261231，ratio of sums）。單邊 p = (1 + #{重抽 Δ ≥ 0}) / 2001。
- **過關**：整體 95% CI 上界 < 0、Holm 調整 p < 0.05、五季至少四季點估計 < 0、四項冇一項 CI 下界 > 0、冇一項點估計 > +0.0005。
- **明顯變差**：整體 CI 下界 > 0。**分唔到**：其餘。最尾一行「判決：值得再驗／REJECT（明顯變差）／樣本分唔到（…）」。
- 把尺自檢：A/A（base 對自己）一定要係零而且唔過關，否則唔判。
- 資料完整性（覆核甲 6）：有效日期、game_id／player_id 係整數、季份同日期對得上、同一球員場次四項日期／季份／分鐘／子集旗一致、
  五季四項行數 = EXPECT；任何一樣唔啱即停。
- 次要（只報）：整個分佈 nll、期望值 MAE、上場時間 MAE；子集：L 預計空出 ≥12 分鐘、L 預計空出負荷 ≥15%、
  L 變化項 ≤ −12 分鐘（上一場缺陣、預計返嚟）、今場新缺陣（賽後先知）。
- **p2 單（base、L1、L2、UB）只報**，冇 Holm。p2 判官用 `{result:nba-absence-p1-20261231}` 接 p1，報跨單差中差
  （L1 − L、L2 − L、UB − L），p1／p2 行同線逐格一樣先計；某臂冇訓練就印「無法比較」，唔會崩（覆核甲 4、丙）。

## 功效估算（開 Colab 之前；`power.py`）
- 線性代理同第一版一樣（EXP-47 樣本外預測、逐季向前最小二乘、Δp ≈ 密度 × Δμ、按日 bootstrap、SE 下限 0.000054），
  z = Φ⁻¹(1 − 0.05/|家族|) = 1.645。代理用嘅 L 欄係**模擬名單版**（同訓練一樣）。
- **只有 L 決定開唔開：L 功效 < 50% 成個實驗唔開**；L1、L2、UB 只報。功效結果唔會改家族、欄、門檻。
- EXP-47 測試行一定要全部配到新欄，配唔齊即停（覆核甲 3）。
- 限制（覆核丙）：代理只估整體顯著性，冇模擬「五季至少四季」同逐項護欄，50% 代理功效唔等於 50% 過關機會；逐季、逐項代理數照印。

## 真名單確認同盈利尺（本機，只報；賠率唔准入 Colab 包）
- `export_list_2100.py`：照 `known_list_2100.py` 讀法（每 (資料夾日, 檔名) 取最早 21:00 快照、美國日、縮寫對照 SAS→SA 等、名正規化、
  狀態 regex）出 `date_us,team_id,team,athlete_id,status21,name`；每個有快照嘅 (美國日, 球隊) 寫齊該隊之前上過陣嘅球員（冇列 = none）。
- `build.py --real-list <csv>`（只准 2027）：用真 21:00 名單代替模擬，**行同一個 `listed()`** 砌同一批欄；冇名單嘅場成場剔走（所有臂一樣）。
- 只有 L 過關先做：`train_final.py`（FINAL_ARMS = ['L']）出 `final_base.pkl`、`final_L.pkl`；本機用 EXP-48 `predict.py`＋`lines.py`
  喺**真名單版 2026-27 表**砌 dev 窗（悉尼 10-21 至 11-30，剔四個留底日）真盤口，`judge.py profit`。**盈利尺一定要用真名單版特徵**。
- 逐日向前（頭 10 日只擬合）：市場 σ(a + b·logit q) 對 模型＋市場；揀邊 EV ≥ 2%、每個球員每場一注。各臂 dev 線集合一定要一模一樣，
  否則唔判（覆核甲 3）。約 16 個判決日，功效低，**唔單獨判**。12 月確認段唔開（要開由悉尼 12-09 起另行登記，見模擬限制 6）。

## 過關後點接正式引擎（早期計劃，**已被「上線前登記」取代**：最後做法係雙模型、朝早名單都用）
正式 21:00 打包時計新底特徵嘅係 `.agents/skills/nba/nba_new_base_features.py`，`nba_engine/new_base.py` 只係讀 package 入面嘅
`new_base.features` 同樹檔計分佈。要食 21:00 名單要改：
1. `nba_new_base_features.py`：喺砌每隊特徵嗰度，用**同一份快照**嘅 `injuries`（同 `export_list_2100.py` 一樣嘅名正規化同狀態 regex、
   名 → athlete_id 用該隊之前上過陣嘅人），按 build.py 主力定義、`LIST_TABLE`／`P_OUT`、`GROUP` 計 L 25 欄；冇 injuries 就成隊寫入 `missing`
   （唔准當全部冇列）。上一場狀態用 game_day 前球隊最後一場。
2. `nba_engine/new_base.py`：`new_base_model.json` 換新樹（`final_L.pkl` 匯出）同欄名清單、`CONTRACT` 加一；`model_value` 捨入規則照用
   （L 欄係浮點 → %.5g 再 %.3g，`z_minutes_gvacn` 唔上線）。舊 package 冇 L 欄 → `missing_feature`，退舊底，唔拋錯。
3. 時點：L 欄只准用 21:00 正式快照嗰刻嘅名單；之後更新嘅名單唔准回寫。上線仍要 Kelvin 批，另行登記。

## 覆核修正對照
| 項 | 修正 |
|---|---|
| 甲 1 W 加盟前場次 | `build.Builder.split`：`i < start` 兩組都排除；測試改加盟前數據唔影響、驗比較組 |
| 甲 2 Holm 縮家族 | `judge.FAMILY` 固定、`family_adjust` 未開臂 p = 1、唔收家族以外臂；功效代理唔再刪臂（L < 50% 就成個唔開） |
| 甲 3 殘缺資料 | `power.complete` 要 EXP-47 測試行全部配到；`judge.py profit` 要各臂 dev 線集合一致 |
| 甲 4 跨單 KeyError | `judge.cross_pairs` 只比較兩張單都有嘅臂，缺就印無法比較 |
| 甲 5 指令 | 測試用 `/usr/bin/python3 -m pytest`；盈利步驟先 `mkdir -p`；p2 判官接 `{result:p1 單號}` |
| 甲 6 完整性 | `judge.check_row` 加日期、ID、季份、同場四項一致檢查 |
| 丙 | 跨單接好；V／W／N／S 唔上載令早期季份留多啲（仍受 20 檔限）；功效代理限制已寫；端到端仍未驗（見指令第 5 步試行） |
| 乙 | EXP-47 S 公式參數涉及較後期數據（舊實驗已披露），各臂共用，今次冇新增 |

## 總指揮要跑嘅指令（repo 根目錄、zsh；我冇跑過任何一條）
```zsh
archive='/Volumes/Kelvin Hardisk 1/WongChoi-Archive'
py="$archive/scratch/nba-model-20261224/venv/bin/python"
src="$archive/research/nba-hoopr-20261224"
table="$archive/scratch/nba-model-20261224/table"; s27="$archive/scratch/nba-model-20261224/season27"
w2="$archive/scratch/nba-absence-20261231/v2"; patch=docs/experiments/patches/nba_absence_share_20261231
ctl="$HOME/WongChoiData/WongChoiControl"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1

# 0. 合成測試（系統 Python 有 pytest；venv 冇）
/usr/bin/python3 -m pytest -q -p no:cacheprovider $patch/test_absence.py
# 1. 新欄（每季，模擬名單）＋合併表；2. 洩漏測試
for f in "$table"/feat.*.csv; do "$py" $patch/build.py "$src" "$w2" ${f:t:r:e} --keys "$f" --merge "$table" || break; done
for d in 2025-02-05 2026-02-05; do "$py" $patch/build.py "$src" "$w2/leak" ${d[1,4]} --keys "$table/feat.${d[1,4]}.csv" --leak-check $d || break; done
# 3. 功效（L < 50% 就停，成個實驗唔開）
"$py" $patch/power.py "$ctl/colab_queue/results/nba-stat-model-20261224/attempt-1/pred.csv.gz" "$w2" | tee $patch/power_v2.txt
# 4. 真 21:00 名單 → 2026-27 真名單版表（盈利尺用；只睇上陣同名單）
"$py" $patch/export_list_2100.py "$src/player/player_box_2027.parquet" "$w2/list_2100_2027.csv"
"$py" $patch/build.py "$src" "$w2/s27real" 2027 --keys "$s27/feat.2027.csv" --merge "$s27" --real-list "$w2/list_2100_2027.csv"
# 5. 打包；唔設 SMOKE 行一次 train.py，佢會報 EXPECT 未填並印出行數同最早日 → 填 train.py EXPECT_ROWS／EXPECT_FIRST
"$py" docs/experiments/patches/nba_player_distribution_20261224/pack.py "$w2/table" "$w2/pack"
PART=p1 NBA_ROOT="$w2/pack" "$py" $patch/train.py
#    試行（40 棵樹、2026 季 4,000 行、五個臂）＋判官試行
mkdir -p "$w2/smoke" && SMOKE=1 XDEV=cpu NBA_ROOT="$w2/pack" NBA_OUT="$w2/smoke" "$py" $patch/train.py
/usr/bin/python3 $patch/judge.py main "$w2/smoke/pred.csv.gz" "$w2/smoke/summary.json" --smoke
# 6. commit 之後抄做檔名（Colab 冇得傳參數）
mkdir -p "$w2/code" && for p in p1 p2; do cp $patch/train.py "$w2/code/train_$p.py"; done
# 7. 入隊＋登記判官（job JSON 照 nba-stat-model-20261224 嗰張改：script = $w2/code/train_<p>.py、input = $w2/pack 20 個 nba.XX.csv.gz、
#    outputs pred.csv.gz／summary.json、"domain": "nba"、GPU T4；時限見下）
python3 .agents/scripts/colab_queue.py add --job-json "$w2/job_p1.json" --title "NBA 隊友缺陣 L 主判 p1（EXP-20261231-01）" --est-cu 0.8 --id nba-absence-p1-20261231
python3 .agents/scripts/colab_followup.py register --id nba-absence-p1-20261231 --judge $patch/judge.py --arg main --arg '{result}/pred.csv.gz' --arg '{result}/summary.json'
python3 .agents/scripts/colab_queue.py add --job-json "$w2/job_p2.json" --title "NBA 隊友缺陣 L1／L2／UB 只報 p2（EXP-20261231-01）" --est-cu 1.5 --id nba-absence-p2-20261231
python3 .agents/scripts/colab_followup.py register --id nba-absence-p2-20261231 --judge $patch/judge.py --arg ablation --arg '{result}/pred.csv.gz' --arg '{result}/summary.json' --arg '{result:nba-absence-p1-20261231}/pred.csv.gz' --arg '{result:nba-absence-p1-20261231}/summary.json'
# 8. p1 過關先做：train.py 填 FINAL_ARMS = ['L'] → commit → cp 做 train_final.py → 入隊（outputs final_base.pkl、final_L.pkl、summary.json；冇判官）
cp $patch/train.py "$w2/code/train_final.py"
python3 .agents/scripts/colab_queue.py add --job-json "$w2/job_final.json" --title "NBA 隊友缺陣最終模型（EXP-20261231-01）" --est-cu 0.3 --id nba-absence-final-20261231
# 9. 本機盈利尺（真名單版表；base 同 L 同一批行）
fin=( "$ctl/colab_queue/results/nba-absence-final-20261231"/attempt-*(n) ); fin=$fin[-1]
mkdir -p "$w2/profit"
for a in base L; do
  "$py" docs/experiments/patches/nba_model_profit_20261224/predict.py "$w2/s27real/table/feat.2027.csv" "$fin/final_$a.pkl" "$w2/profit/pred27_$a.npz" || break
  "$py" docs/experiments/patches/nba_model_profit_20261224/lines.py "$w2/profit/pred27_$a.npz" "$src/player/player_box_2027.parquet" "$HOME/WongChoiData/NBA_Market_Eval/ledger" "$w2/profit/lines_$a.csv" dev || break
done
/usr/bin/python3 $patch/judge.py profit "$w2/profit"
```

## Colab 用量估計（以 EXP-47 實測推；未核實）
- 起點：EXP-47 `model.json` 實際 **829 秒**（356,760 行、T4），即一個臂（分鐘＋四項 × 兩段式／直接式 × 五季）。
- 假設時間 ∝ 欄數 × 行數（`colsample_bytree` 0.5、hist）。欄數：base 102、L 127、L1 107、L2 107、UB 115。
  行數：每行多 43 欄，20 檔放得落嘅行大約 × 108/151 ≈ 0.72（未核實；保守用 1.0 估上限）。

| 單 | 臂 | 秒（行數 × 0.72） | 秒（上限 × 1.0） | CU（T4 1.5／粒鐘，上限） | 時限（上限 × 1.5） |
|---|---|---|---|---|---|
| p1 | base、L | ≈1,340 | ≈1,860 | ≈0.8 | 47 分鐘 |
| p2 | base、L1、L2、UB | ≈2,520 | ≈3,500 | ≈1.5 | 88 分鐘 |
| final | base、L（只訓練一次，約 0.3 倍） | ≈400 | ≈560 | ≈0.25 | 15 分鐘 |

合共上限約 **2.5 CU**（第一版估 2–20 CU）。T4 時限超過正式評分空檔（`colab_queue add` 會拒）先改 CPU（`"gpu": "none"`）。

## 未核實嘅假設
1. hoopR `player_box_<年>.parquet` 有 OREB／DREB／FG3A；有 2027 檔（第一版 22 季已砌到，2027 未跑過 build）。
2. 快照 `injuries` 嘅值係字串（known_list 已用 regex 讀過，冇報錯）；`team_abbreviation` 同快照縮寫經對照後一致（export 會印對唔到幾多）。
3. 打包後由邊季起、`EXPECT_ROWS`（pack.py 印出）。
4. Colab xgboost 支援 `device`（EXP-47 用過）。
5. `NBA_Market_Eval/ledger` 係 EXP-48 `lines.py` 用嘅 ledger 資料夾（其他 NBA 實驗都用呢個，未同 EXP-48 執行記錄逐字對）。
6. `colab_next_steps` 會將「判決：只報（…）」當純分析；「值得再驗（…）」冇否定字。
7. 新測試（第二版 22 條）未喺本機跑過（我唔可以行指令）；第 0 步一定要先過。
8. `/usr/bin/python3` 係 3.9 而且有 pytest（覆核實機證實）。

## 唔做／限制
- 唔改正式引擎、新底樹檔、入分；過關都要再用未睇過嘅日子確認先問 Kelvin。
- 唔喺結果出咗之後改欄、門檻、臂、家族、名單表；L 臂多欄當一組判，過關都唔講到邊一欄有用。
- 第一版 V／W／N／S 唔開；UB、L1、L2 只報，唔准做最終模型。

## 封存前總指揮裁定（2026-12-31，未見任何重訓結果）
- 第二輪獨立覆核冇擋主判 p1（base 對 L）；擋嘅係盈利尺、L2 解讀同指令流程。
- **盈利尺未封存、暫時鎖住**：p1 過關先修（真名單來源雜湊、預期線集合、失敗即停），再獨立覆核先跑。
- **L2 唔係淨係改位置合組**：主力定義同分鐘算法都同舊 `vacated` 唔同，所以 L2 只答「上一場缺陣換一套口徑有冇用」，唔准歸功於 F/C 合組；L1 對 L 亦包含變化項，唔可以單獨歸因於項目份額。
- 功效預估（全部 405,916 行）：L −0.000494（四季、四項全部同方向）、L1 +0.000056、L2 +0.000117、UB −0.001182。
- 訓練用美國日 2014-11-03 至 2026-06-13，241,254 行、20 檔。
- 模擬名單用咗今場真相加實測錯報率抽樣，每場每人獨立；真名單錯誤可能連續幾日同一個人，實際效果可以細過今次結果。過關都要用真名單向前確認。
- 封存 sha256：
  - `build.py` 3b809212ae4ab1eddbf242cc6b8f7184fd92a052f036875f7273ffee7572c3db
  - `train.py` f854e84aeedfbd541052e3980534552c6e241ad8cdfe628241db0d1af661643c
  - `judge.py` ff7949ca71be61ee7883624ddfb58ee93b9d45472a7454ca7717df6d8a602d12
  - `power.py` d8cfe7db0668561219c27ae5db34b4c1565032444c0dd398ba983836af54c679

## 主判結果（p1，2026-12-31 16:58）
L − base 過盤 log-loss −0.00111 [−0.00130, −0.00093]，Holm p 0.0005；五季 −0.00127／−0.00119／−0.00096／−0.00129／−0.00086；
PTS −0.00180、REB −0.00101、AST −0.00143 全部 CI < 0，FG3M −0.00019 [−0.00040, +0.00001] 分唔到；上場時間 MAE −0.032 分鐘。405,916 行、1,014 日。
**過關**（用模擬名單；未同莊家比）。

## 真名單核對（睇最終模型任何輸出之前登記）
`realcheck.py`：2026-27 真 21:00 名單、美國日 10-26 至 11-30（剔留底日），L 對 base 過線 log-loss。12 月唔用（留俾 I493 同之後確認）。
真名單明顯變差就唔接正式；確認或者分唔到，就由五季歷史主判，按 Kelvin 12-28 原則（好過現行就先試上線）交獨立覆核後接駁，連撤回監察。
真盤口盈利尺只報、唔做上線條件，亦唔會用嚟聲稱贏到莊家。
- **結果（總指揮 2026-12-31）**：真 21:00 名單核對（27 日、3,123 個球員場次）L − base −0.00052 [−0.00134, +0.00025]，樣本分唔到、冇明顯變差，按上面登記由五季歷史主判。
cad6f1c7f8184540ba2b4cd2c0e5b0ac11b91096af5b6e4f9e2f7578e0b2ed8b  docs/experiments/patches/nba_absence_share_20261231/realcheck.py

## 上線前登記（2026-12-31，開關打開之前寫死；之後唔改，要改就開新版本）
接駁：`nba_new_base_features.absence_context`（L 25 欄）→ `nba_engine/new_base.absence_probabilities` → `legs._apply_official`；
開關 `WC_NBA_ABSENCE_BASE` 未設 = 開，設 0 = 關（關住時腿同 sidecar 冇任何 L 欄位、收據冇額外 L 項，機率同揀注同改動前一樣）。
任何一樣唔齊都只退**現行新底**（唔係舊底）並寫原因。
- **更正（第二輪覆核甲 6）**：之前寫「收據、快取鍵逐位同改動前一樣」唔成立。測試只證明關住時冇額外 L 欄位／manifest，
  冇同基準版本比；收據記錄引擎原始碼 SHA 同 `code_revision`，今次改咗 `featured.py`／`legs.py`／`new_base.py`／`report.py`／`run.py`，
  所以更新程式之後現有快取會失效重計。呢個係正常保護，唔放寬快取驗證。
**唔改**：市場混合比重、揀注門檻、排程、launchd、D10 檔。

工程師自己定嘅兩個門檻（唔係研究判決，亦冇用任何正式結果揀）：
1. **名單時效**：每隊賽前傷停名單（計 L 嗰刻 package 入面嗰份；19:00 預熱、21:00 正式、朝早更新都可以）`captured_at` 一定要 ≤ 計 L 欄嗰刻、相差 ≤ 30 分鐘（沿用 `nba_availability.MAX_AGE_SECONDS`）、
   而且早過開波；計 L 嗰刻都要早過開波。另加（覆核甲 1）：L 塊記低嘅每隊名單時間要同而家 package 嘅
   `meta.availability.team_captured_at` 逐隊一樣，任何時段更新名單之後舊 L 塊即失效（`list_superseded`），每個賽前時段最多重計一次；
   重計只換 L 塊，已驗證嘅 102 欄唔准覆蓋（覆核甲 3）。
2. **撤回監察 `ABSENCE_BASE_60`**（`forward_eval.py`，判決式喺 `frozen_specs.NBA["ABSENCE_BASE_60"]`）：
   `START = "2027-01-01"`（開關第一日；常數，唔會跟住開關日自動變）；每條 .5 雙邊有價線用首個雙邊報價嘅賽前 production snapshot，
   Δ = log-loss(p_official) − log-loss(p_official_new_base)，退回現行新底或者舊底嘅線 Δ = 0；
   首 60 個已結算賽日一次終判，整日重抽 2,000 次（seed 20261231），95% 下界 > 0 = 建議撤回（Kelvin 決定）；其餘 = 維持。唔會自動改模型或開關。

沿用、唔係新定：匯出逐行 P(X≥線) 差 ≤ 1e-9（同 EXP-47 `export_trees.py`）；`--rows` 試跑永遠唔發佈；完整驗收要全部行核對，
pkl／summary 一定要喺 Colab 完成紀錄 `<colab_queue>/done/nba-absence-final-20261231.json` 入面、sha 對得上，紀錄 sha 寫入 manifest。
（第二輪甲 5）完成紀錄只由正式 control root（`wongchoi_paths.control_state_root()`）嘅 `colab_queue/` 攞，`outcome` 一定要係 `ok`；
樹檔改名同 manifest 兩步寫入，中途中斷 = SHA 不符 = 退返現行新底，重跑補返，唔另設交易機制。
現行新底 `NEW_BASE_60` 撤回監察開關開咗照計：讀入層用同一行封存嘅 `p_official_new_base` 對 `p_final`（L 機率唔入樣本），門檻、日數、判決、已封存結果檔唔郁。

顯示（唯一定義 `nba_engine/featured.py`：`ABSENCE_LABEL`／`ABSENCE_TOOLTIP`／`trial_badge`／`fallback_reason`）：
用 L 嘅場標「新模型＋傷停名單（試上線・監察中）」，tooltip：按賽前傷停名單估隊友空出嘅上場時間、出手、籃板；歷史五季準過之前新底；未證明贏莊家。
（第二輪甲 3）朝早更新嘅名單照用 L（名單更新只會更準），但唔准寫死 21:00：報告有名單時間就加「傷停名單 MM-DD HH:MM 悉尼」（`featured.absence_list_time`）。
退回嘅場寫「用緊現行新底（原因）」，冇精選嘅場都照寫（第二輪甲 4）。report／run／Telegram 卡／dashboard 一律 import，冇新版面；
dashboard 「點解揀」用 `p_new_base_absence`、標「用新模型＋傷停名單計」（第二輪甲 2）。

## 正式計法對研究表（2026-12-31，`live_parity.py`，只比特徵）
美國日 12-20、12-22 共 13 場封存 21:00 快照：207 個球員場次，121 個 25 欄全部喺容差內（取三位有效數字、差 ≤1.1%）；其餘 86 個只喺籃板／助攻／出手份額有細差（最大 0.12 個標準差，中位 0.024），
缺陣人數同分鐘欄全部一樣 → 名單對名同計法一致，差異推斷係 ESPN box 同 hoopR 事後更正唔同步（未逐條核實）。每場計算最長 1 秒。
匯出：3,123 行逐行核對，P(X≥線) 最大差 6e-15。

## 接駁最終設計（2026-12-31 晚）
- 102 欄補算同提取流程同現行版一樣，永遠唔計 L。L 只喺「確定要重出報告」之後，用私人副本獨立計（上限 20 秒、每時段一次）。
- 程序成功、L 可用、綁定而家名單、其他資料一致、正式檔冇變，五樣齊先持鎖合併；否則正式檔唔郁，退現行新底。
- 新計 102 欄同封存值只容許 1e-9 相對浮點尾差（Python 3.9／3.12 `sum` 唔同），保留封存值。
- 對名只睇自己隊名單。研究版將兩隊名單合埋對名，撞名先會有分別。
- 今晚 19:00 真資料副本喺生產 Python 3.12 實跑：9 場全部可用，每場約 1.1 至 2.5 秒。
- 已知留低：L 有效但樹檔暫時讀唔到會令報告重出（同現行新底處理一樣）。

## 真盤口盈利尺結果（12-31，只報）
獨立覆核兩份 PASS 之後只開一次；manifest sha256 488beea49cf42785d70e8f792ae182b3093bb2edc58602542e4233ed37c92ecc。特徵表用同一份名單重砌，逐位元組一樣。
**未能證明加入 L 有助贏市場**：L 減 base +0.00017 [−0.00011,+0.00050]（4,525 條線、16 個判決日）；L 揀到 63 注，功效低。下面「去水市場」係逐日重新擬合過嘅市場對照。
```text
base：dev 窗 7277 條線；帳本預期 7277 條；漏 0、多 0
L：dev 窗 7277 條線；帳本預期 7277 條；漏 0、多 0
帳本預期但冇線（逐類）：冇名單 467、冇特徵 917、冇賽果 411
base：最後係數 [-0.009, 0.981, 0.107]
L：最後係數 [-0.009, 0.98, 0.12]
判 4525 條線、16 日（頭 10 日只擬合）
【base】模型＋市場 − 去水市場：+0.00013 [-0.00031, +0.00058]
　揀邊：40 注、中 15（命中 37.5% [16.7%, 45.9%]）、-9.1u、ROI -22.8% [-65.3%, -6.2%]
　分層（只報；已知缺陣 = 21:00 名單 Out 嘅主力隊友平時上場時間合計，唔用賽後缺陣；按日 bootstrap 95%）：
　　買細×已知缺陣 <20 分鐘：13 注、模型估 48.6%、實中 5（38.5% [33.3%, 50.0%]）、ROI -19.2% [-30.8%, +7.5%]
　　買細×已知缺陣 ≥20 分鐘：27 注、模型估 48.6%、實中 10（37.0% [0.0%, 48.9%]）、ROI -24.4% [-100.0%, -0.8%]
　　買大×已知缺陣 <20 分鐘：0 注
　　買大×已知缺陣 ≥20 分鐘：0 注
【L】模型＋市場 − 去水市場：+0.00030 [-0.00029, +0.00093]｜減 base：+0.00017 [-0.00011, +0.00050]
　揀邊：63 注、中 27（命中 42.9% [28.0%, 50.0%]）、-6.4u、ROI -10.2% [-41.5%, +5.4%]
　分層（只報；已知缺陣 = 21:00 名單 Out 嘅主力隊友平時上場時間合計，唔用賽後缺陣；按日 bootstrap 95%）：
　　買細×已知缺陣 <20 分鐘：22 注、模型估 50.3%、實中 9（40.9% [0.0%, 50.0%]）、ROI -14.4% [-100.0%, +5.8%]
　　買細×已知缺陣 ≥20 分鐘：35 注、模型估 49.4%、實中 15（42.9% [22.2%, 52.6%]）、ROI -13.3% [-53.8%, +5.4%]
　　買大×已知缺陣 <20 分鐘：4 注、模型估 40.5%、實中 2（50.0% [0.0%, 100.0%]）、ROI +37.5% [-100.0%, +175.0%]
　　買大×已知缺陣 ≥20 分鐘：2 注、模型估 47.2%、實中 1（50.0% [0.0%, 100.0%]）、ROI -6.0% [-100.0%, +88.0%]
判決：只報（盈利尺；賠率只喺本機）
```
