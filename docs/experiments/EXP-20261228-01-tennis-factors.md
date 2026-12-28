# EXP-20261228-01｜網球機器學習單獨用（A）：逐組因素邊際貢獻（預先登記）

> 2026-12-28 登記，結果出之前寫死。今次只跑 Phase 1（8 組，Holm 分母 8，樹數 600）；Phase 2 未開，要另行登記。

- **狀態**：草稿已寫，**已登記，跑緊 Phase 1（三張 Colab 單）**。
- **起因**：EXP-20261227-02（A：完全唔睇 v2 嘅 28 欄反對稱 LightGBM）已由總指揮確認為最佳底；今次以 A 為底，① 逐組因素拎走睇邊際貢獻（發球、評分、近況、排名、級別、輪次、對賽、壓力），② 逐組加未用嘅賽前公開因素。
- **老實講**：呢份 `tennis2/tennis.0{0,1,2}.csv` 表已經係**第五次**用（-37 搵線索、-10 確認、-11 樹修正、EXP-20261227-02 單獨用、今次）。p 值偏樂觀，**唔係獨立確認**；任何過關項目都只係候選，獨立證據只可以靠上線之後嘅 forward，入唔入分係 Kelvin 決定。

## 1. 同舊實驗有咩唔同

| 實驗 | 底 | 問乜 | 同今次分別 |
|---|---|---|---|
| EXP-20261224-37 | v2（校準） | 7 個維度逐個查剩餘資訊 | 舊底係 v2，唔係 A |
| EXP-20261226-10 | v2（校準） | 確認 17 條線索 | 舊底係 v2，線性／殘差 |
| EXP-20261226-11 | v2＋樹修正（M） | 5 條未用資料＋發球比重拆走邊際貢獻 | 舊底係 M（有 b1/b2 起點）；今次底係完全唔睇 v2 嘅 A |
| EXP-20261227-02 | v2（V）／M | A／S 單獨用定合併好 | 今次固定 A 同佢揀出嘅 `rounds`，拆組／加組 |
| EXP-20261116-17 | 收盤市場 | 疲勞對市場剩餘資訊（2026 tennis-data.co.uk） | 嗰個用 2026 實際比賽日＋市場尺；今次用 2021–2025 賽事開始日、純模型機率 log-loss |

## 2. 底（A）同接線核對

- 輸入表（Phase 1）：同 -10／-11／EXP-20261227-02 一模一樣嘅 `tennis2/tennis.0{0,1,2}.csv`（`prep.py` 強制核對 `dim_confirm_20261226/SHA256SUMS`）。
- 方向同反對稱：100% 重用 `tennis_mlalone_20261227/remote.py`（主體由 `match_id` sha256 決定，完全唔睇 `z_rating_model`；雙向訓練；預測 `(f(x)−f(−x))/2`）。
- 樹數 `rounds`：固定用 EXP-20261227-02 `a/alone.json` 揀出嗰個 `rounds['A']`（由 `--rounds=` 傳入，`judge.py` 強制核對同 `--ref` 一致），全部比較臂共用同一樹數。
- 接線核對：
  - 每張 Colab 單 `wiring_base_loss_6fold == 0.6419944689441873`（容差 `1e-9`）。
  - 跑 `V` 嘅每張單按日總和、`days`、`n`、`part` 同 `--ref` 一致（`< 1e-9`）。
  - 跑 `A` 嘅單按日總和同 `columns['A']` 同 `--ref` 一致（`< 1e-9`）。
- 補值：`m_*` 同所有 `z_*_edge` 差值欄補 `0.`；原始統計差值欄缺就留空（同 EXP-20261227-02）。

## 3. ① 逐組因素（Phase 1 — 即刻可過現有 `vq.py` 守門）

> **重要實況核實**：A（28 欄）**本來冇「對賽 (h2h)」同「壓力 (pressure)」**！但呢兩組嘅欄位全部已經喺 `tennis2/tennis.0{0,1,2}.csv` 入面，而且已經喺 `colab_queue.DOMAIN_COLUMNS['tennis']` 白名單入面，所以呢兩組改用 **ADD 臂** 測試，唔會假裝佢哋喺 A 入面。

| 臂 | 類型 | 改動欄位 | 共用欄（照 -11 擁有權規則，**未剷晒擁有者會留低**） | 總欄數 |
|---|---|---|---|---|
| `drop_serve` | 拎走 | 刪 `z_serve_edge`, `z_serve_first`, `z_serve_second`, `z_serve_return`, `z_serve_ace`（5） | 冇 | 23 |
| `drop_rating` | 拎走 | 刪 `m_rating`, `z_rating_overall`, `z_rating_surface`, `z_rating_has_rank`（4） | 留 `z_rating_rank_gap`（同 `rank` 共用）、`z_rating_n`（同 `round` 共用） | 24 |
| `drop_form` | 拎走 | 刪 `m_form`, `z_form_edge`, `z_form_win10`, `z_form_opponent`（4） | 留 `z_form_n90`（同 `round` 共用） | 24 |
| `drop_rank` | 拎走 | 刪 `m_rank`, `z_rank_edge`, `z_rank_top_n`（3） | 留 `z_rating_rank_gap`（同 `rating` 共用） | 25 |
| `drop_level` | 拎走 | 刪 `m_level`, `z_level_edge`, `z_level_n`, `z_level_surface_n`（4） | 冇 | 24 |
| `drop_round` | 拎走 | 刪 `m_round`, `z_round_edge`（2） | 留 `z_rating_n`（同 `rating` 共用）、`z_form_n90`（同 `form` 共用） | 26 |
| `add_h2h` | 加入 | 加 `z_h2h_edge`（補 0，唔加對稱 `z_h2h_n`）（1） | — | 29 |
| `add_pressure` | 加入 | 加 `m_pressure`, `z_pressure_edge`, `z_pressure_big`（補 0）, `z_pressure_tiebreak`, `z_pressure_saved`（缺留空）（5） | — | 33 |

## 4. ② 未用賽前公開因素逐欄核實（對照 `tennis_wc.db` 結構）

> 以下按 repo 內 `store/migrations.py`、`sources/ingest_sackmann.py`、`store/history_observations.py`、`model/features/feature_builder.py` 逐欄核對；**實際數據覆蓋率請總指揮先跑 `audit_tennis_db.py`**，唔預先作數字。

| 候選因素 | DB 結構化表有冇？ | 賽前拎唔拎得到？ | 處置（Phase 2） |
|---|---|---|---|
| **場地轉換** (`switch`) | ✅ `player_match_history.surface` | ✅ 只睇 `match_date < day` 且唔同 `tournament_external_id`，照 `round_order` 排先後；唔依賴實際打波日 | **納入 `add_switch`**（3 欄：`z_switch_diff`, `z_switch_surface_streak`, `z_switch_n30_surface`） |
| **休息日數** (`rest_days`) | ⚠️ 只有賽事開始日 `match_date` | ❌ 2021-07→2025 兩個來源記嘅係**賽事開始日**，唔係實際打波日（EXP-20261224-37 限制 1；`tennis_table.py` 專登剔走 `z_rest_edge`） | **唔做真休息日數**；只用「距對上次賽事開始日」做代理（歸入 `add_fatigue`） |
| **連場疲勞** (`fatigue`) | ⚠️ 有 `service_games_played`, `deciding_set_won`, `round`, `format`；**冇** `minutes` | ⚠️ 同賽事內連場計唔到；但之前已開始賽事（`match_date < day` 且唔同 `tournament_external_id`）嘅近 30 日場數／服務局數／打滿 3 盤或以上場數可做跨週負荷代理（註：`ingest_sackmann._deciding_set_won` 只要 `len(sets)>=3` 就非空，BO5 直落三盤亦計）。兩星期大滿貫可能重疊（由 `audit_tennis_db.py` 量實際比例） | **納入 `add_fatigue` 代理組**（4 欄：`z_fatigue_days_gap`, `z_fatigue_m30`, `z_fatigue_svg30`, `z_fatigue_deciding30`）；明確標記唔等於比賽日疲勞 |
| **其他 DB 已有未入 A 賽前欄** (`extra`) | ✅ `double_fault_count`, `hold_rate`, `break_rate`, `break_points_converted`, `break_points_chances`, `deciding_set_won`, `lost_first_set`, `comeback_after_losing_first_set`, `rankings_history.ranking_points` | ✅ 全部經 `F.as_of_clause()`（同 `raw_facts` 一樣）或 `RankingReader.select(player_id, day)`（只用 `ranking_date < day`、剔 mock／無日期來源） | **納入 `add_extra`**（7 欄：`z_extra_df_rate`, `z_extra_hold_rate`, `z_extra_break_rate`, `z_extra_bp_conv`, `z_extra_deciding`, `z_extra_comeback`, `z_extra_rank_pts`） |
| **室內外** (`indoor_outdoor`) | ⚠️ `tournament_levels.indoor_outdoor` 欄存在，但 `ingest_sackmann.py:182` 傳入 `None` | 歷史 CSV 唔帶；`confirmed_metadata.py` 只填咗少量現役大賽 | **先由 `audit_tennis_db.py` 量度填充率**；預期歷史 DB 唔夠用，預設**唔做** |
| **左右手** (`handedness`) | ❌ `players` 表冇；`ingest_sackmann.py` 冇存 `winner_hand`/`loser_hand` | 結構化 DB 冇（`audit_tennis_db.py` 會順便探測 `raw_api_responses`/`payload_archive` 有冇留低原始 CSV body） | **今次唔做**；要補做需由壓縮原檔或免費公開 Sackmann/TML CSV 另行抽取 |
| **年齡** (`age`) | ❌ `players` 表冇；`ingest_sackmann.py` 冇存 `winner_age`/`loser_age` | 同上 | **今次唔做** |
| **身高** (`height`) | ❌ `players` 表冇；`ingest_sackmann.py` 冇存 `winner_ht`/`loser_ht` | 同上 | **今次唔做** |
| **比賽時長** (`minutes`) | ❌ `player_match_history` 冇 `minutes` 欄 | 同上 | **今次唔做** |
| **旅程／國家／時區／海拔** (`travel`) | ❌ `tournaments` 表只有名／tour／external_id，冇經緯度／時區／海拔；`players` 表冇 `ioc` | ❌ DB 完全冇座標／時區／國籍表 | **唔做** |

## 5. 判決規則、統一方向同 Holm

- **統一方向（負 = 嗰組因素有幫助）**：
  - `drop_k`：計 **`loss(A) − loss(drop_k)`**（負 = 拎走 k 之後變差，即係 k 喺 A 入面有邊際貢獻）。
  - `add_k`：計 **`loss(add_k) − loss(A)`**（負 = 加上 k 之後變好，即係值得跟進）。
- **標準誤／四段／p**：同 EXP-20261227-02 `judge.py` 完全一樣——標準誤按開始日聚類；四段 = 計分開始日按四分位切；單邊常態 p。
- **Holm 家族分母**：
  - Phase 1：**8**（6 個 drop ＋ `add_h2h` ＋ `add_pressure`）。
  - Phase 2：**8 ＋ 啟用嘅額外組數**（若 `switch`, `fatigue`, `extra` 全啟用 = **11**）。啟用邊幾組必須喺跑任何 Colab 單**之前**定好，唔准睇結果加減。
- **每組「過關」條件**（缺一不可）：
  1. 95% CI 上界 `< 0`
  2. Holm 校正 `p < 0.05`
  3. 四段最少 **3/4 段**係負
- **總判決輸出（兼容 `colab_next_steps.verdict()`）**：
  - 有最少一個 `add_*` 組過關 → `判決：值得再驗（<過關嘅 add 組>）`（候選，仍須正式重播＋forward＋Kelvin 批先入分）
  - 冇任何 `add_*` 組過關 → `判決：FAIL`（唔加新因素；報告同時會逐行印邊啲既有 `drop_*` 組證明有邊際貢獻／邊啲分唔開）
- **唔判情況（`SystemExit`）**：臂唔齊或重複、每日總和／場數／四段缺行、各單 `days/n/part/V/rounds` 唔一致、接線六折底 ≠ `0.6419944689441873`、`A` 或 `V` 同 `--ref` 唔一致、`columns['A']` 同 `--ref` 唔一致、`dim_confirm_20261226/judge.py` sha256 變咗。

## 6. 功效預估

- 參考 -10 單條線索標準誤約 `0.0008`，EXP-20261227-02 預期不同模型間標準誤約 `0.0010–0.0015`。
- 同一份底 A 只改 1–5 欄嘅邊際貢獻標準誤預期較細（約 `0.0005–0.0010`，未量過）。
- Holm 最嚴一關 `0.05/8`（單邊 z≈2.50；分母 11 時 z≈2.61），連 CI 上界 `< 0`，80% 功效大約需要 **3.3×se**：
  - 若 `se ≈ 0.0005` → 約 `0.0017`
  - 若 `se ≈ 0.0008` → 約 `0.0026`
  - 若 `se ≈ 0.0010` → 約 `0.0033`
- 稀疏特徵（如 `z_h2h_edge` 95% 為 0）大多量唔到；「分唔開」只代表今批數據未證實邊際貢獻，**唔等於一定冇用**。判決會印每個臂實測 `se`。

## 7. 洩漏核對

| 項目 | 點處理 |
|---|---|
| v2 方向同數值 | 全部臂用 `prepare(raw.assign(z_rating_model=1.))`＋反對稱訓練與預測；`assert` 排除 `b1/b2/z_rating_model/z_h2h_n/m_serve` |
| 賽果 | 按開始日重訓，訓練段早過測試日 ≥ 14 日（`daily_folds`） |
| 樹數 | 固定用 EXP-20261227-02 頭 40% 日子揀出嘅 `rounds`（唔喺今次結果上重揀） |
| 額外 `extra` 欄 | 嚴格用 `F.as_of_clause()`（同 `raw_facts` 一致）及 `RankingReader.select(player_id, day)` |
| 額外 `switch`/`fatigue` 欄 | 嚴格用 `match_date < day` 且唔同 `tournament_external_id`；`audit_tennis_db.py` 同時量化 13 日內重疊比例 |
| 主體對齊 | `build_extra_table.py` 逐行斷言 `won == y`、`match_date == date`、`tour == tour` |
| 上傳守門 | 冇賠率、冇盤口；日期 `<= 2026-11-30`；每檔 `<= 10MB`、每單 `<= 20` 檔 |

## 8. Colab 切單、時間同 CU 估算

照 EXP-20261227-02 估算（28 欄雙向 LightGBM，每棵約 20ms × 302 次重訓）：
- `rounds = 150`：每臂 ≈ 900s（15 分鐘）
- `rounds = 300`：每臂 ≈ 1,800s（30 分鐘）
- `rounds = 600`：每臂 ≈ 3,700s（62 分鐘）
- `rounds = 1200`：每臂 ≈ 7,300s（122 分鐘）

`prep.py` 按 `--rounds` 自動控制每單臂數（預計總時長壓喺 12,000s 以下，timeout 設 14,000s；當 `rounds >= 600` 只喺第一張單重跑 `A`，其他單照跑 `V`＋接線核對）。CPU `none` 0.08 CU／小時，每張預留 `0.33 CU`：
- 若 `rounds = 300`（Phase 1，8 臂 + A）：約 3 張單，預留 ≤ 1.0 CU（實際約 0.35 CU）
- 若 `rounds = 600`（Phase 1，8 臂 + A）：約 5 張單，預留 ≤ 1.65 CU（實際約 0.7 CU）
- 若 `rounds = 1200`（Phase 1，8 臂 + A）：9 張單，預留 ≤ 3.0 CU（實際約 1.4 CU）

## 9. Phase 2 上傳守門變更建議（**今次唔改 `.agents/scripts/colab_queue.py`**）

Phase 1 只用現有 `tennis2/tennis.0{0,1,2}.csv`，**即刻過到 `vq.py`**。
Phase 2 若經總指揮覆核並決定開跑，需先將以下因素組加入 `colab_queue.py`（並同步去 `/Users/imac/wongchoi-scheduler/.agents/scripts/colab_queue.py`）嘅 `DOMAIN_COLUMNS['tennis']`：

```text
|switch_(?:diff|surface_streak|n30_surface)
|fatigue_(?:days_gap|m30|svg30|deciding30)
|extra_(?:df_rate|hold_rate|break_rate|bp_conv|deciding|comeback|rank_pts)
```

（全部係 `z_<組>_<名>` 形式，冇賠率字眼，唔會開返任意 `z_`。）

## 結果（2026-12-29，預先登記判官自動判，只判一次）

34,398 場、600 棵樹、8 組 Holm。負數＝嗰組有幫助。

| 組 | Δlog-loss | 95% CI | 四段同向 | 校正 p | 判決 |
|---|---:|---|---:|---:|---|
| 發球（拎走） | −0.00132 | [−0.00202, −0.00062] | 4/4 | 0.00072 | ✅ 保留 |
| 評分（拎走） | −0.00552 | [−0.00689, −0.00415] | 4/4 | 9e-15 | ✅ 保留 |
| 近況（拎走） | −0.00050 | [−0.00095, −0.00005] | 4/4 | 0.09 | 未證實 |
| 級別（拎走） | −0.00059 | [−0.00115, −0.00002] | 4/4 | 0.10 | 未證實 |
| 排名（拎走） | +0.00030 | [−0.00007, +0.00067] | 1/4 | 1 | 未證實 |
| 輪次（拎走） | +0.00006 | [−0.00006, +0.00017] | 1/4 | 1 | 未證實 |
| 對賽（加入） | −0.00006 | [−0.00015, +0.00003] | 4/4 | 0.36 | 唔加 |
| 壓力（加入） | −0.00020 | [−0.00048, +0.00009] | 3/4 | 0.36 | 唔加 |

現行模型輸入照留，新加兩組冇過關；評分冇改。第二輪（場地轉換、疲勞）要先修好審計腳本方向問題同守門欄名先開。
