# EXP-20270102-21 澳洲近績穩定性（consistency_score）兩個錯：預先登記量度

- **狀態**：📝 預先登記（2027-01-02）。第一步（純描述）用舊 dump 跑過一次，數字見「第一步結果」（嗰次讀入咗 11-24 起
  資料，見該段補記；安全重現入口已改好、未重跑）；第二步程式已寫好、
  **未跑、未入隊、未登記判官、未睇任何賽果**。I628：**只準備量度，未決定上唔上線**。
- **平台**：AU
- **改到嘅檔案**：`engine_core.py` 加兩個研究開關（預設關＝逐位不變）；測試 `tests/test_consistency_research_flags.py`；
  `patches/au_consistency_fix_20270102/`：`compare.py`（第一步）、`build.py`／`run_step2.py`／`judge.py`（第二步）。
- **搜索過嘅舊記錄**：EXP-20261103-02（第 2 點首次記低錯①）、EXP-20261227-05（D11 混合判法）、EXP-20261224-61、
  `au_dump_engine_leaves.py`、`au_daily_auto/resources/au_tabicl_frozen.json`。

## 兩個錯、兩臂（分開量，唔做合併臂）

| 臂 | 開關 | 舊行為 | 開咗之後 |
|---|---|---|---|
| ① 直接對位 | `WC_AU_RESEARCH_REPEAT_FIX=1` | `track_record_line` 有字串 `同場同程: 1:` 就當「直接對位」，唔理名次；2 戰以上反而唔算 | 解析 `同場同程: N:W-S-T`，完整紀錄、N ≥ 1 而且 W+S+T ≥ 1 先當直接對位；否則行原有「同場樣本」分支 |
| ② 輸距趨勢 | `WC_AU_RESEARCH_MARGIN_FIX=1` | 名次格冇 `(-xL)` 就成行唔計，頭馬永遠冇輸距 → 近仗贏過嘅馬趨勢計錯或者唔夠 3 個數 | 冇輸距而名次係第 1 → 當 0.0 L；有寫輸距（包括 `+xL`）照舊；第 10 名等唔受影響 |

- 兩個開關互不影響；**base ＝兩個都關**，臂① 只開①，臂② 只開②。臂② 只喺 `_consistency_score()` 入面起作用；
  臂① 改嘅係 `_repeatability_brief()`，除咗 `_consistency_score()` 用，`narrative.py`（約第 150、183–184 行）
  亦用佢寫報告文字，所以開咗臂① 報告入面「同類設置下，…」嗰句都可能變。預設關閉時正式輸出冇變。
- consistency_score 唔係任何矩陣維度嘅 leaf（`dimensions.py` 權重 None），只經表現質素後備影響 `ability`；
  但佢係混合模型嘅直接輸入 `f_consistency_score`。所以預期 `ability` 有變嘅馬少過 consistency 有變嘅馬，混合模型會有更多變化。

## 第一步：純描述，唔睇賽果

第一步（第二次覆核後改）唔再用 `au_dump_engine_leaves.py`（佢掃全 archive、冇日期上限，仲會讀賽果 `pos`／`sp`），
改用第二步同一個重播入口 `build.py replay`：重播階段逐行讀名單、一見 > 11-23 即停，只將 08-05 → 11-23 嘅場次交畀
`replay_official.py`，之後嘅場次資料夾唔會打開；重播特徵已剝走賽果同市場。

    S="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-consistency-20270102"
    PACK="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/pack"   # 同 -61 同一個 pack
    B=docs/experiments/patches/au_consistency_fix_20270102
    for ARM in base arm1 arm2; do python3 $B/build.py replay --arm $ARM --pack "$PACK" --root "$S"; done
    python3 $B/build.py replay --arm base --pack "$PACK" --root "$S/rerun"      # 確定性：第二次 base
    python3 $B/compare.py "$S/replay_base" "$S/replay_arm1"
    python3 $B/compare.py "$S/replay_base" "$S/replay_arm2"
    python3 $B/compare.py "$S/replay_base" "$S/rerun/replay_base"            # 要零差

- `compare.py` 打開任何特徵檔之前，先核兩邊 `arm_env.json`：dev_end = 2026-11-23、場次日期係真實日期而且 ≤ 11-23、
  同一引擎同一名單；唔啱即拒絕，一行特徵都唔讀。之後逐行讀，一見唔存在／dev 窗以外嘅日期即停。舊 dump 一律唔收。
- 只報：consistency 有變嘅匹數同場次、升跌匹數、|Δ| 平均／中位／最大、Δ 分佈、`ability` 有變匹數同場次，
  同埋其他欄有冇意外郁（應該只得 consistency 下游：表現質素、近績質素、含佢哋嘅維度）。冇賽果可讀。
- base 兩次重播對比要零差（確定性）。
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
- **單臂分類次序（第二次覆核後補清，未睇結果）**：先睇 Holm，後睇護欄。Holm 唔顯著 → 分唔到（護欄過唔過都係）；
  顯著而 Δll < 0 → 反而差；顯著而 Δll > 0 → 護欄過＝過關、護欄唔過＝護欄唔過。即係護欄只會攔住過關，
  唔會蓋過分唔到／反而差；每臂護欄結果照喺詳情列出。
- 只跑一次；唔准換窗、換指標、換模型設定、加合併臂去救。
- **最後一行（覆核後補清，未睇結果）**：上面係逐臂判讀，兩臂詳情（Δll、CI、p、Holm、Gold、Good、AUC、護欄、單臂判讀）
  全部印喺前面；最後一行只出**一個**標準判決，配合 `colab_next_steps.py` 現有分類：
  - 任何一臂過關 → `判決：過關（<邊臂>）`（兩臂都過就兩臂並列）→ 歸「值得跟」。
  - 否則按上面預先登記次序，揀第一個有臂符合嘅類別：分唔到 → `判決：分唔到（<邊臂>未有證據改善）`（歸「未分到」）；
    反而差 → `判決：唔過——改咗反而差（<邊臂>）`；護欄唔過 → `判決：護欄唔過（<邊臂>）`（兩者都歸「放低」）。
  - 即係一臂分唔到、另一臂反而差或者護欄唔過，最後一行係「分唔到」；個別臂嘅結果要睇前面詳情。
    例：臂① Holm 唔顯著而護欄唔過、臂② 顯著倒退 → 臂①＝分唔到、臂②＝反而差 → 最後一行「分唔到」（歸「未分到」）。
  - base 重覆預測唔一致（|Δll| > 1e-5）→ 判決無效：唔計兩臂、`judge_summary.json` 唔寫兩臂判決，判官以非零結束，
    自動跟進當「判唔到，要查原因再補跑」。
- 重訓描述（兩個一齊修）只報 Δll 同 CI，唔計 p、護欄、Gold、Good、AUC（判官只計每場頭馬 log-loss），唔入 Holm、唔出判決。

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

**現況（2027-01-02 覆核修正後）**：第 2、3 項已由 `patches/au_consistency_fix_20270102/` 三個腳本處理，未跑：

- `build.py replay`：逐臂正式重播；逐行讀名單、一見 > 11-23 即停，只將 08-05 → 11-23 嘅場次用 `--meetings`
  交畀重播，之後嘅場次唔會打開；`arm_env.json` 記低 `dev_end`。
- 日期檢查（`build.py`、`compare.py`）除咗格式仲要係真實日期（`2026-09-31`、`2026-10-00` 拒絕）。
- `build.py pack`：先用 mkdir 原子佔住 `--out`（同時打包同一個 `--out`，後嗰個即刻失敗），喺入面砌好先 rename；
  中途失敗會清返。只收上面夾咗日期嘅重播；唔讀第一步 dump；標籤（race_id, horse_no）集合要同名單完全一樣（唔齊就停，
  空白名次照留），manifest 記低標籤、腳本、分片同四份本機特徵 sha256；最後印判官登記命令（`--dep` 記低
  evaluate.py 等共用程式、四份本機特徵、manifest 同標籤檔）同入隊命令，兩個都要 Kelvin／總指揮決定先行。
- `judge.py`：共用程式經 `WC_REPO_ROOT` 搵（封存後照用到）；判之前核 pred.csv、腳本、分片、四份本機特徵、標籤指紋，
  同標籤身份集合，任何一項唔啱即停。判讀見上面「最後一行」。

## 限制（預先講明）

- 同一段 dev 第六次睇，唔係新證據。
- 訓練 context 係舊 consistency 寫法；「只換輸入」量到嘅係現有模型對新輸入嘅反應，唔係重新訓練後嘅效果。重訓效果要另開實驗。
- EXP-20261103-02 當時試改①見過 2,264 匹 consistency 郁、156 場次序變（舊引擎版本，唔係今次結果）。

## 第一步結果（2027-01-02，5,047 場／49,184 匹，到 2026-11-23；冇讀賽果）

> 覆核補記：呢次用嘅 dump 係 `au_dump_engine_leaves.py` 掃全 archive 出嘅（base dump 記錄 6,546 場），
> 即係包含 2026-11-24 之後嘅場次；當時 `compare.py` 先將成份 JSON 讀入記憶體、之後先按 `--until` 篩走。
> 下面數字只計 ≤ 11-23，11-24 起嘅場冇入計數、冇入訓練或判決，但就違反咗「唔讀 11-24 起資料」嘅要求。
> `compare.py` 已改成只收 `build.py replay` 夾咗日期嘅重播（打開特徵檔之前核 `arm_env.json`），舊 dump 一律唔收；
> 下面數字保留作描述，第二步唔再用呢批 dump。要重現就照上面「第一步」新命令重跑（未跑）；
> 名單係 -61 dev（4,748 場），同呢批 dump 嘅 5,047 場範圍唔同，數字唔會一模一樣。

| 臂 | 穩定性分有變 | 升／跌 | |Δ| 中位 | `ability` 有變 |
|---|---:|---:|---:|---:|
| ① 直接對位要真係上過名 | 5,231 匹（10.6%）、2,991 場 | 1,181／4,050 | 2.70 | 1,136 匹、675 場 |
| ② 頭馬當輸 0 L | 5,562 匹（11.3%）、2,648 場 | 2,589／2,973 | 3.00 | 608 匹、308 場 |

其他欄只有預期下游（`performance_quality_score`、`form_quality_score`）有變。

### 正式重播版第一步（2027-01-02 19:1x，只到 2026-11-23，4,748 場／46,702 匹；冇讀賽果）

| 臂 | 穩定性分有變 | 升／跌 | |Δ| 中位 | `ability` 有變 |
|---|---:|---:|---:|---:|
| ① | 5,052 匹（10.82%）、2,840 場 | 1,128／3,924 | 2.70 | 109 匹、95 場 |
| ② | 5,912 匹（12.66%）、2,762 場 | 2,754／3,158 | 3.00 | 5 匹、5 場 |

base 重播兩次零差；其他欄只有預期下游有變；零錯、零漏場。即係引擎排名近乎唔受影響，主要經混合模型輸入起作用。

## 第二步補充（未跑、未睇任何結果時加）

主判仍然係兩臂「凍結只換輸入」＋Holm。另加一條**描述**：兩個錯一齊修，訓練同測試都用修正後特徵（重訓），只報 Δll 同 CI，唔判 PASS。

## 第二步結果

（未跑）
