# EXP-20261201-21：換騎方向及客串騎師（預先登記）

狀態：已完成 —— REJECT（四臂皆於 dev 止步；holdout 2024-09-01..2026-07-31 0% 未觸碰）。基準版本 `e8f6cbc9`；四臂獨立、預設關閉，未併入 `main`。

## 語料與時間

庫內可見香港歷史正式出賽，包括沙田、跑馬地及國際賽；以日期、場次、馬匹去重，核對騎師別名、國際賽日覆蓋和缺季。2019/20 暖機；dev 為 2020-09-01 至 2024-07-31，2020/21 為校準季，其後三季逐季向前驗證。loader 必須在開檔之前限日期；每項先驗只使用香港日期嚴格早於賽日的行，剔除同日所有場次。禁止讀取或計算 2024-07-31 以後的指標。

## 凍結候選

A、B、C 僅處理 baseline 實際觸發的換騎 −1.5，沿用現有上仗騎師來源；缺資料或身份不能配對時沿用 baseline。

- A：比較新舊騎師同日兩季香港實績基礎分，未加人馬、同程等調整；只有新分比舊分低超過 3 分才扣，剛好低 3 分免扣。任一實績缺失則沿用 baseline。
- B：同馬同騎在港先前至少 2 仗且至少 1 次前三，免扣；否則沿用 baseline。
- C：所有 baseline 換騎扣分歸零。
- D：保留原換騎規則。今季加上季少於 30 仗才重估；庫內歷來少於 30 仗直接給基礎分 60，截斷既有海外馬匹往績替代騎師評分的後備路徑。否則每仗按相隔日數賦權 `2**(-days/730)`，勝率及上名率以 `k=100` 向同窗同權全港率收縮，沿用現行轉分公式。

## 驗證及先驗功效

以 `hkjc_history_replay_eval.py run` 包裝 `hkjc_eval_harness.py`，同 SHA、同場同馬，輸出矩陣；A/A 逐匹分數及排名一致。檢查 3 分、29／30 仗、回配、缺值及預設關閉時 golden 120 匹一致。

只用首個校準季估每臂 C（實際改分馬次／可評馬次）及 G（該組相對其餘馬前三率差，按 baseline 排名分層再標準化）。D 加、減分組分開估，減分組反向，以覆蓋較大組預定功效；方向不符或無法估計即停止。每臂以 `power_precheck.py --platform hkjc BASE --window dev --coverage C --gap-pp G --seeds 5` 檢查：0–2 次 PASS 不開、3 次邊緣、4–5 次開。不可代入舊頭六騎師 +5.5pp。

## 預先登記判決（本任務不執行）

四臂同一 Holm 家族，α=0.05，未開臂 p=1。m3 雙軌：臂內取兩路有效單側 p 較細者乘二，上限 1；未過該路護欄設 p=1。追市場軌須 v5.2 PASS 且 `paired.gap_change ≤ 0`，報 CI；贏市場軌須市場尺 B PASS、排名損失 CI 下界 ≤0、v5.2 護欄 2 及 4 過關。列 A、B 免扣交集、各自獨有及 C 餘集，配對報 C−A、C−B，不事後拼臂；另報頭二入三甲匹數差及首選贏差。dev 入圍後由 Claude 按合約處理一次 holdout 確認，是否上線由 Kelvin 決定。

## Opus 補充（2026-12-02，開跑前）
- Terra 核實：`features/jockey.py:69` 騎師冇評級（tier 60）時以**匹馬** PDF 海外往績代填騎師分 70／85。Opus 查 2026 年全部 HKJC 場次 Logic：**觸發 0 次**（連續評級覆蓋晒現役騎師）。國際賽周客串騎師可能觸發 → 由 D 臂截住（基礎分 60）；live 暫時唔另外改。
- 預先登記由 Opus commit（Codex 委派規則唔准 commit）。

## Opus 裁定（2026-12-02，dev dump 之前）
「loader 開檔前限日期」改為跟 HKJC 慣例：`hkjc_history_replay_eval.py run --meeting-root hkjc-history/replay_all --since 2020-09-01 --until 2024-07-31` 限 dev 窗；harness 載入全庫但逐賽日 as-of，洩漏由「追加未來賽果不變性」測試證明（同 EXP-20261201-20 一致）。其餘登記不變。

## 2026-12-04 執行結果（Colab 8-core CPU strict dev <= 2024-07-31）

1. **校準季（2020-09-01..2021-07-31；835 場／10,185 匹馬）＋ 5-seed `power_precheck`**：
   - **Arm A**：`n_in=4,506`，`C=44.24%`（0.442415），`stratified_gap_pp=+2.905pp`（unstratified `-1.000pp`）→ `power_precheck` **5/5 PASS（`open`）**
   - **Arm B**：`n_in=998`，`C=9.80%`（0.097987），`stratified_gap_pp=+1.009pp`（unstratified `+6.481pp`）→ `power_precheck` **0/5 PASS（`stop_low_power`）**
   - **Arm C**：`n_in=6,475`，`C=63.57%`（0.635739），`stratified_gap_pp=+0.413pp`（unstratified `-4.825pp`）→ `power_precheck` **0/5 PASS（`stop_low_power`）**
   - **Arm D**：正組 `n_in=84`（`stratified -5.508pp`）、負組 `n_in=44`（`stratified -0.893pp`）→ **`stop_nonpositive_or_zero_gap`**

2. **Arm A Full Dev 評估（2020-09-01..2024-07-31；352 個賽日、3,323 場、1,021 場排名有變、0 excluded、`sample_hash: 7e151beab7227a172a07961d773471324a6ffdfbeb6b7414c8e07608e75ad8df`）**：
   - 裁決：**`REJECT`**（`primary_regression: gold`）
   - `gold`：dev `-0.11pp`（-0.001062），terminal `-0.20pp` `[-1.00, +0.40]`，cohorts `all -0.12pp`（沙田草地 `0.00pp`、沙田泥地 `0.00pp`、跑馬地 `-0.29pp`、直路 1000 `-1.85pp`）
   - `good_positional`：dev `+0.21pp`（+0.002125），terminal `+0.40pp` `[-0.40, +1.20]`，cohorts `all +0.24pp`（沙田草地 `+0.43pp`、跑馬地 `+0.07pp`、直路 1000 `+1.23pp`）
   - Ranking：`top3_capture_at5` terminal `-0.27pp`（`[-0.73, +0.20]`）、`mean_top3_model_rank` terminal `+0.0067`（`[-0.0033, +0.0160]`）、`champion_delta_pp` `all +0.03pp`

3. **計算資源與數據隔離**：
   - 於 Colab 8-core High-RAM CPU（strict dev-only bundle，經 regex 排除 `> 2024-07-31`）完成，共耗 `~0.14 CU`，VM 已停機（0 active）；結果封存於外置碟 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/jchange3-colab/results/`。
   - **Holdout（2024-09-01..2026-07-31）0% 未觸碰**；實驗分支 `claude-hkjc-jockey-change-20261201`（`a62ec744`）維持關閉、**不併入 `main`**。
