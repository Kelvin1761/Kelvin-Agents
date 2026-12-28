# EXP-20261227-02：網球機器學習單獨用定合併好

- **狀態**：**判決 PASS，選用 A**（見第 10 節）。12-28 Kelvin 批 A 直接試上線做正式勝率；上線閘同撤回監察見第 11 節。
- 登記時狀態（保留原文）：已登記，未跑。A、S 兩臂未睇過任何結果。
- **起因**：Kelvin 12-27 原話：「網球if machine learning is better no need to 合併, use the best model」。
- **老實講**：EXP-20261226-11 主單結果登記前已經見過（全模型 M 對校準 v2 Δlog-loss −0.0096）。所以 V、M 兩臂嘅數已知，今次嘅臂、欄、判法係睇完 M 先寫。A、S 未睇過。
- **同一份表第四次用**（-37 搵線索、-10 確認、-11 樹修正、今次）。p 值偏樂觀，**唔係獨立確認**，獨立證據只可以靠上線之後嘅 forward。

## 1. 假設
H1：樹模型完全唔睇 v2（唔睇 b1／b2／z_rating_model，連主體方向都唔受 v2 影響），單獨用嘅逐場 log-loss 低過 v2 底（V），亦低過合併修正（M）。
H2：將 v2 勝算當普通輸入欄畀同一個樹模型（S），好過 M 同埋好過 A。

## 2. 臂
全部用 -11 同一輸入表（`tennis2/tennis.0{0,1,2}.csv`，`prep.py` 核對 `dim_confirm_20261226/SHA256SUMS`）、同一批計分場次、同一套按開始日重訓（訓練段早過測試日 14 日或以上）。

| 臂 | 內容 |
|---|---|
| V | v2 底：b1、b2 喺同一套按日重訓入面重新校準（-11 `calibrated()`） |
| M | -11 全模型（合併修正）：-11 `trees()` 原封不動、同一份單入面重跑；M−V 同埋 V 平均要同 -11 主單相差 < 1e-9，否則唔判 |
| A | 單獨用：由原始表砌（見第 3 節），每場正反兩個方向都訓練，預測取 (f(x)−f(−x))/2；冇起點校準，由零開始 |
| S | A 再加 b1（原始表方向嘅 z_rating_model，差值，同樣反號）做普通輸入欄；唔加 b2 |

LightGBM 參數照 -11（`dimension_deep_remote.LGB`），只有樹數另揀（第 4 節）。

## 3. A／S 點樣做到完全見唔到 v2
- **方向陷阱**：`prepare()` 用 z_rating_model 正負決定主體，咁「邊個係主體」本身已經話晒 v2 睇好邊個。A、S 改用原始表方向：主體 = `match_id` sha256 第一個位元組單雙數決定（`tennis_official.row_for`），同 v2 無關。做法係 `prepare(raw.assign(z_rating_model=1.))`：方向全部 +1 = 唔轉，m_ 欄同賽事條件照用 -11 同一段程式計。
- **反對稱**：訓練時每場放兩行：x 同 −x（差值欄反號、賽事條件唔變），y 同 1−y。預測 = (f(x)−f(−x))/2，主體掉轉預測剛好反號，所以 log-loss 同主體揀邊個無關。
- **證明**：`test_mlalone.py::test_alone_ignores_v2_direction` 將 z_rating_model 全部反號、再打亂，A 嘅預測逐位不變（V 會變，證明真係擾動咗）。
- **補值**：`s['fill']` 同 `z_serve_edge` 嘅差值欄補 0（= 冇分別；正反兩方向合埋嘅中位數本身就係 0，即係 -11「補最早段中位數」用喺雙向表上面）；原始資料留空，同 -11 一樣。
- **A 仍然睇到 Elo**：z_rating_overall／z_rating_surface 係 v2 嘅輸入（開波前評分），唔係 v2 嘅輸出。樹可以自己由呢啲同組件差值砌返近似 v2 嘅嘢，呢個就係「機器學習單獨用」嘅意思：用同一批原始資料，唔用 v2 嘅合成公式同結果。

### 欄位（A 共 28 欄；S 多 b1 共 29 欄）
| 欄 | 來源 | 係咪「主體減對手」差值 | 處理 |
|---|---|---|---|
| m_round, m_form, m_level, m_rank | 對應 z_*_edge 補 0 | 係 | 反號；補 0 |
| m_rating | z_rating_surface − z_rating_overall | 係（兩個差值相減） | 反號；補 0 |
| z_round_edge, z_form_edge, z_level_edge, z_rank_edge | 正式組件勝率 − 0.5 | 係（B 嘅勝率 = 1 − A） | 反號；補 0 |
| z_rating_overall, z_rating_surface | 開波前評分勝算 logit | 係 | 反號；補 0 |
| z_rating_rank_gap | log(對手排名／主體排名) | 係 | 反號；缺就留空 |
| z_rating_has_rank | 有排名(主體) − 有排名(對手) | 係 | 反號；缺就留空 |
| z_rating_n, z_form_n90, z_form_win10, z_form_opponent, z_level_n, z_level_surface_n, z_rank_top_n | 原始往績，主體減對手 | 係 | 反號；缺就留空 |
| z_serve_edge | 發球組件勝率 − 0.5 | 係 | 反號；補 0 |
| z_serve_first, z_serve_second, z_serve_return, z_serve_ace | 原始發球數據，主體減對手 | 係 | 反號；缺就留空 |
| x_hv（挑戰賽）, x_awt（女子）, x_dist（硬地） | 賽事條件 | **唔係** | 唔反號 |
| b1（只 S） | 原始方向 z_rating_model | 係（logit，上下限對稱） | 反號 |

唔入嘅：z_h2h_n（交手場數，兩邊一樣，唔係差值）、m_serve（同 z_serve_edge 重覆）、b2、z_rating_model（A）。`alone_inputs()` 會 assert。

## 4. 樹數（揀一次，之後凍結）
A、S 各自由 {150, 300, 600, 1200} 揀一次：只用最早訓練段（頭 40% 日子），先排除首個計分日之前不足 14 日嘅資料，再用剩餘日子尾 20% 做驗證，訓練要早過驗證第一個開始日 14 日或以上；1,200 棵訓一次，逐個樹數計驗證 log-loss，揀最低（打和揀少）。揀完全部向前重訓都用嗰個數。其他參數唔郁。

## 5. 判法（睇 A、S 結果之前寫死）
- 三個比較：**A−V、A−M、S−M**（負 = 前者準啲）。標準誤按開始日聚類（同 -11 `summary()`）；p = 單邊常態；**Holm 分母 3**。四段 = 計分開始日按四分位切（同 -11 `stat()`）。
- 「過關」(k) = 95% CI 上界 < 0、Holm 校正 p < 0.05、四段最少三段係負。
- **v2 做輸入最好**：S−M 過關，而且 S−A 95% CI 上界 < 0（「S 好過 A」，唔入 Holm 家族，係附加條件）→ 用 S。
- **單獨用最好**：A−V 同 A−M 都過關 → 用 A。
- **分唔開**：A−M 或 S−M 嘅 CI 跨零 → 如果 A−V 過關而且 A−M 上界 < +0.0010（不劣）→ 用較簡單、唔使再依賴 v2 嘅 A；否則維持 M。
- 其他情況維持 M。M 自己係咪過關由 -11 判，今次唔判。
- `judge.py` 印：四臂平均 log-loss、AUC、十格校準（預測／實際）、ATP／WTA／挑戰賽分組；三個比較連 Holm；S−A 同 M−V；分開印最低樣本平均損失同按規則選用嘅模型，最後一行 **「判決：PASS」或者「判決：FAIL」**（PASS＝A 或 S 取代 M）。
- **唔判嘅情況**（`SystemExit`）：臂唔齊或重複；每日總和、場數或四段缺行；幾張單嘅開始日、場數、四段、V 按日總和、M 欄唔一模一樣；接線六折底 ≠ 0.6419944689441873；樹數唔喺名單；M−V、V 平均、場數、M 欄同 -11 主單 `tree.json` 唔一致；判決依賴（`dim_confirm_20261226/judge.py` 嘅 `holm`）sha256 變咗。
- 唔准換窗、換欄、換參數、換指標。holdout（2026-12-01 之後）同賠率一律唔用。

過關都只係**候選**：之後要過正式重播、forward，入分要問 Kelvin；市場尺唔喺 Colab 做（賠率唔准上傳）。

## 6. 洩漏核對
| 項目 | 點處理 |
|---|---|
| v2 方向 | A、S 用原始表方向（match_id 指紋）；反對稱預測；測試證明 z_rating_model 反號／打亂 A 逐位不變 |
| v2 數值 | A 冇 b1／b2／z_rating_model；S 只係多 b1（賽前已知） |
| 賽果 | 訓練只用開始日 ≤ 測試日 −14 日；同 -11 `daily_folds` 同一套 |
| 樹數 | 只用頭 40% 日子入面、首個計分日前至少 14 日嘅資料揀；測試證明之後嘅賽果掉轉都唔影響揀法；14 日邊界有測試 |
| 補值 | 常數 0，冇用任何統計 |
| 特徵 | 同 -11：`raw_facts` 只用開始日之前往績；Elo 係開波前評分 |
| 上傳 | 同 -11 一樣嘅三個 CSV（冇價、冇盤口；日期 ≤ 2026-11-30） |
| 已知偏差 | v2 嘅 35% 場地份額用同期數據揀（-11 已列）；V、M、S 受影響，A 透過 Elo 欄都間接受影響 |

## 7. 功效
- -10 單條線索對底標準誤約 0.0008；A−V、A−M 係兩個好唔同嘅模型比較，逐場差值大啲，估標準誤 0.001–0.0015（未量過）。
- Holm 最嚴一關 0.05/3（單邊 z≈2.13），連 CI 上界 < 0，80% 功效大約要 3×se ≈ **0.003–0.0045**。M−V 已知 −0.0096，所以 A 要做到 v2 底再好 0.004 左右先過得 A−V。
- **不劣門檻 +0.0010 好緊**：se 0.0012 嘅話，A−M 點估計要大約 ≤ −0.0014 先過；即係 A 唔比 M 明顯好就好大機會維持 M。呢個係刻意保守（維持現狀）。
- 判決會印每個比較嘅 se，事後可以照實報量唔量到。

## 8. 限制
1. 同一份表第四次用，M 結果已知；A、S 嘅欄、樹數名單、不劣門檻都係睇完 M 先定。
2. A 冇睇 v2 用嘅關鍵分（pressure、big_match）、交手、疲勞組件；欄位照指示（-11 樹欄＋發球＋賽事條件），對 A 唔算有利。
3. LightGBM 參數係 -11 為「150 棵修正殘差」而設，冇為由零開始重調；只揀樹數。雙向表 `min_data_in_leaf=200` 實際約等於 100 場。
4. 訓練數據去到 2025-12，上線時模型舊咗大約一年；過關只代表機率準咗，**唔等於贏莊家**。
5. 研究版 Elo 由 `start_of_day_rating` 重算；正式引擎要搬特徵（-11 第 10 節）先用得。

## 9. Colab 單、時間同 CU
- **兩張 CPU 單**（`prep.py`）：`a` = V＋M＋A；`s` = V＋S。每張都做接線核對同 V；judge 核對兩張 V 一模一樣，再用按日總和相減砌 S−M、S−A。
- **時間估算**：-11 每臂約 316 秒（150 棵、302 次重訓 ≈ 每棵 7 毫秒）。A／S 行數雙倍、欄 20→28，估每棵約 20 毫秒，加正反兩次預測；1,200 棵最壞約 24 秒／重訓 × 302 ≈ **7,300 秒**（600 棵約 3,700、300 棵約 1,800、150 棵約 900）。揀樹數一次約 1 分鐘。單 `a` 最壞約 7,700 秒、單 `s` 約 7,400 秒，timeout 14,000 秒。四臂放一張最壞約 15,000 秒會超時，所以分兩張。
- **CU**：`none` 0.08 CU／小時；預留每張 (14000+600)/3600×0.08 ≈ 0.33 CU，兩張 0.66；實際最壞約 0.35。
- **輸入**：3 個 CSV，每檔 ≤10MB（`prep.py` 強制）。**輸出** `alone.json`：每臂每個開始日 log-loss 總和、每日場數、四段、報告、樹數、驗證 log-loss；冇逐場表，估 < 200KB。
- **接線核對**：每張單 `wiring_base_loss_6fold` 一定要等於 0.6419944689441873。

用法：
```bash
python3 docs/experiments/patches/tennis_mlalone_20261227/prep.py <輸出資料夾> <tennis2 表資料夾>   # 印兩句 colab_queue add
python3 docs/experiments/patches/tennis_mlalone_20261227/judge.py a/alone.json s/alone.json --ref=<-11 main tree.json>
```

程式：`patches/tennis_mlalone_20261227/`（`remote.py` 接喺共用計法＋網球輸入＋ -11 `remote.py` 後面，`setup／calibrated／trees` 原封不動 import）。相關合成測試見 `test_mlalone.py`；登記時（2026-12-27）未跑過任何一張 Colab 單。

## 10. 結果（2026-12-27，自動判決）

34,398 場，2023-04-10 至 2025-12-17，全部係 dev。**PASS，選用 A（單獨用）。**

| 比較 | 每場 log-loss 差 | 95% CI | 四段 |
|---|---|---|---|
| A − V（校準 v2） | −0.01039 | [−0.01255, −0.00822] | 4/4 負 |
| A − M（合併） | −0.00081 | [−0.00167, +0.00005] | — |
| S − M | −0.00087 | [−0.00171, −0.00003] | — |

- 樹數 600。S 同 A 分唔開，所以揀較簡單嘅 A。
- 限制：底係校準 v2，未同莊家價比過；同正式 Elo v2 嘅比較見第 11 節。

## 11. 上線（Kelvin 2026-12-28 批：A 直接試上線做正式勝率，取代原本「紙上影子」計劃）
**核對時未啟用。** 試上線・forward 監察所需嘅現行公式對比、12% 收縮、年度凍結同程式一致性已過 manifest 閘。12-28 核對時正式資料根未有模型檔。歷史 v2 Elo 可以事後重建，欠入庫版本，賽前可得性仍未證實。**未證明贏到莊家。**
**上線閘（寫死，唔過唔准上）**：同一批歷史計分場次，A 對「今日生產完整勝率」（表 `z_rating_model` = v2 底＋全部加減分＋2%–98%，
即 12-28 起 ELO_V2_SINCE 真正行緊嗰條）逐場 log-loss 差，標準誤按開始日聚類（judge `stat()`）；**95% CI 上界 < 0 先上**，
否則停手。`vs_production.py` 計、過咗先寫入 manifest 嘅 `vs_production`；正式模組見唔到上界 < 0 就全部用舊公式。
研究表冇賠率，敏感度測試將兩邊勝率同時向 0.5 收縮 12%，再要求 95% CI 上界小於零。按 manifest，34,398 場中 1,071 場缺 v2，餘下 33,327 場、301 個開始日。

| 每場 log-loss（A 減現行公式） | 差 | 95% CI |
|---|---:|---:|
| 原勝率 | −0.007806 | [−0.009603, −0.006010] |
| 兩邊同做 12% 收縮 | −0.006853 | [−0.008389, −0.005318] |
| 按曆年凍結 | −0.007733 | [−0.009594, −0.005872] |

**凍結模型**：`freeze.py`，同一張 Colab 單程式、Colab 揀嘅樹數、LGB 參數；訓練段 = 全部有賽果嘅行（開始日早過上線日 14 日以上）。
模型 JSON 放資料根 `models/tennis_ml_alone_A.json`，repo 只放 manifest（sha256、樹數、訓練截止日、輸入欄、核對結果）。sha 對唔上 = 退返舊公式並標明。
年度凍結測試以每年 1 月 1 日前至少 14 日嘅資料各訓練一次，再計嗰個曆年嘅比賽，最多相隔 399 日。上線模型用到 2025-12-17，2027-01-21 前要重新凍結。

**每日計分同 Colab 對得返**（Colab 冇出逐場表，所以分三段證）：
1. `freeze.py --walk-forward`：本機照 Colab 按日重訓一次，每日 log-loss 總和對 alone.json（≤1e-6）；
2. `freeze.py`：正式純 Python `ml_alone.score()` 對 LightGBM 全部行 ≤1e-9；正式 `features()` 對 `alone_inputs()` 逐位一樣；
3. `parity.py`：正式每日入口同訓練表 builder 用同一份今日 DB、同一套 as-of 規則。至少 300 場砌到、逐欄一致同全部 logit 差 ≤1e-6 先過。只證明程式一致，唔證明歷史時點。

按 manifest，按日重訓對到 34,398 場、302 日，逐日 log-loss 總和最大差 1.99e-13。純 Python 對 LightGBM 最大差 0，輸入欄一致。程式一致性抽查 400 場，有 387 場兩路都砌到，逐欄一致，最大 logit 差 0。6 場缺 v2 評分，7 場缺場地。

**特徵同一份 code**：`tennis_official.py` 嘅 `raw_facts／official／row_for 計欄` 同 `dim_confirm build.py` 嘅 v2 評分換算搬入
`tennis_wc/model/features/ml_inputs.py`，兩個研究程式改 import 返（-11 第 10 節第 2 步）。每日數字照 build.py 寫 CSV 嘅 `%.7g` 進位。

**逐欄資料時點（落注時拎唔拎到）**
| 欄 | 來源 | 時點規則 | 每日版 |
|---|---|---|---|
| z_rating_overall／z_rating_surface | `player_elo_history_v2` `start_of_day_rating` | 當日之前賽果（唔含當日） | 同；冇就成場退返舊公式 |
| z_*_edge（round／form／level／rank／serve） | 正式組件（`_component_probabilities`） | 往績 `match_date < 當日` 而且（13 日前或當日 00:00 UTC 前已入庫） | 同（`official()` 冇開賽時間 = 同訓練一樣） |
| z_rating_rank_gap／has_rank | 排名（`RankingReader`） | 當日之前已公佈 | 同；live 可以用 current_rank 後備（≤2 日，正式規則） |
| z_serve_*、z_form_n90／win10／opponent、z_level_n／surface_n、z_rank_top_n、z_rating_n | `raw_facts`（Sackmann／tennismylife） | 同上 as-of 規則、近 364 日 | 同 |
| x_hv／x_awt／x_dist | 賽事級別、巡迴賽、場地 | 賽前已知 | 每日用賽事設定（`tournament_levels`）。A 缺場地時用定價及開賽前已入庫嘅同站場地版本（`historical_fixture_surfaces`），`pricing.model.ml_alone.surface_source` 記低來源。級別／巡迴賽唔喺訓練範圍 = 退返舊公式 |

已知差異（parity 會量，唔改模型遷就）：① 訓練表日期 = 賽事開始日，每日版 = 真比賽日，比較遲嘅輪次每日版會多睇到同一賽事較早輪次；
② 訓練表嘅往績多數係事後補入庫，近 13 日幾乎全部唔計，每日版入庫及時就計入；③ Sackmann WTA 2026-05 之後停更，WTA 原始往績欄 live 可能變稀
（`parity.py --live-days` 只報覆蓋率診斷）。兩邊場地、級別同有效往績一致時，A 重用正式球員特徵；有差異就用訓練規則計。

**唯讀效能核對**：真 DB、凍結模型同賽前模擬截點，每邊四次取中位數。26930 補到往年泥地，A 真正出分，關／開係 0.935／0.977 秒（+4.5%）。
23667 用正式硬地同相同往績，只砌兩位球員嘅特徵各一次，關／開係 1.010／1.020 秒（+1.0%）。兩場 A 輸入都同共用訓練 builder 逐欄一致。
12 月真 DB 有 266 場 Sportsbet 挑戰賽單打（已剔除名稱帶 `Doubles` 或 `Dbls` 嘅雙打），78 場查到往年場地版本。用開賽前 1 秒做模擬截點，53 場真係行到 A，23 場欠 v2 評分，2 場嘅場地未到截點。

**用到正式勝率嘅位置**：`match_pricing.price_match_snapshot`（揀邊、edge、分段風險、公平價、最低可接受賠率）→ `predictions`；
`pricing/props.py`（所有盤口用 p_a）→ `prop_tracker` → `select/featured.py`（edge／EV／max20／揀注）；`publish/daily_view.py`（顯示）；
`select/betfair_clv.py`；`engine_api.py`；`select/elo_forward.py`（已改：A 上線後照比 v2 公式對 v1）。門檻一個都冇改。
淡季未有有效精選重播。A 嘅撤回監察量度勝率準確度；K253 首 250 注嘅 ROI 量度成套揀注規則嘅表現。A 對精選回報嘅獨立影響仍然未知。

**撤回監察（上線前寫死）**：`select/ml_forward.py`；只計 A 真係用咗嘅場次；預測要早過開波同賽果；3,000 場（最少 20 個賽日）判一次；
A 減舊公式 log-loss 按賽日 bootstrap 95% CI **下界 > 0 → 建議撤回**，否則維持試上線；夠數推 Telegram（`telegram.forward_milestone`），
總板（`publish_forward_board`）列「網球機器學習勝率・試上線・forward 監察中」。退回 = `TENNIS_ML_ALONE=0`。dashboard 同精選 card 標同一標籤，tooltip 講明未證明贏莊家。
