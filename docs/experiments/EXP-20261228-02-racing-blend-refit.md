# EXP-20261228-02｜澳洲／香港：混合排名底上重擬引擎全部比重（預先登記）

> **狀態**：2026-12-28 登記，結果出之前寫死；**只開香港一張 Colab 單；澳洲功效 0% 唔開**（見第 6 節，以第 6 節為準）。
> **平台**：AU ＋ HKJC（兩個獨立市場，各自一套腳本與判決）。
> **規矩**：只用 dev 期語料；唔開 holdout；賠率唔入模型；只做研究，**永遠唔自動改 live 權重或混合參數**（PASS 都要 Kelvin 決定）。

## 1. 同舊實驗有咩唔同（先搜後開）

| 舊實驗 | 當時做法 | 今次分別 |
|---|---|---|
| EXP-20261127-33（AU） | 純引擎 `au_matrix_refit.fit_consensus`（Dirichlet 400 draws），只重擬 6 個外層維度；舊尺 v3 REJECT（Good 時間塊 3/6），但 SP／BSP 同市場差距 −0.0027 [−0.0043, −0.0011] | 改用**現行混合底**（引擎＋TabICL `au_tabicl_frozen.json`）、改用 **au_logloss_ruler v2**；改用條件 logit 向現行有效權重收縮（λ 只喺訓練段內揀），一次過放開全部 leaf（共 21 欄，零變異欄自動鎖定），並加報 ② 逐維度分拆 |
| EXP-20261222-41（AU） | 事後線性對照，同時塞入 `ability`＋`m_*`＋`f_*`＋`barrier`＋`weight_kg`，用固定 ridge 0.002，純診斷 | **唔再塞入重複 `ability` 同 `m_*`**（免得共線攤薄），直接用非冗餘 `f_*` leaf 基底＋exact offset（零改動 max\|Δ\| < 1e-6），向現行比重收縮，並接返正式 TabICL 混合 |
| EXP-20261124-14（HKJC） | 表現數字 base 上 6 維度 L2 C=0.1 重擬，dev Δll +0.00002、holdout **+0.00071 顯著變差** | 唔碰 holdout；改喺**現行混合底**（`sd.jsonl` 引擎＋檔位×跑法＋TabICL F2 `hkjc_model_blend.json`）做 **Benter offset 條件 logit**，非初出馬用非冗餘 17 `f_*`＋`m_distance_fit`（18 欄，避開 EXP-20261216-13 嘅 rank-15 共線），收縮強度 λ 由訓練段內 2 折時間前推揀 |
| EXP-20261216-13（HKJC） | 純引擎 7 維度＋`distance_fit`（固定 `form_line`／`trackwork`），v5.2 Δll −0.00014 [−0.00028, +0.00001] REJECT；17 leaf 探索臂因共線延後 | 用 L2 向現行比重收縮直接解決 17 leaf 共線，**並將 TabICL 混合分作為固定 offset** 放入擬合；同時保留純引擎先重擬再混合及 dim-only 兩個對照欄方便同 EXP-20261216-13 比較 |

## 2. 現行正式底（Baseline）

- **AU**：EXP-20261224-61 正式重播 `features.csv.gz`（`ability`，2026-08-05 → 2026-11-23，計分窗 2026-10-19 → 2026-11-23）＋凍結 TabICL `p_win` 混合（`blend_receipt.deltas` ＋ `au_tabicl_frozen.json`：`a=0.19080263285720847, b=0.7259164263558285, engine_weight=0.8502033329849582, clip=1e-4`）。
- **HKJC**：`sd.jsonl`（引擎＋檔位×跑法，2020-09-01 → 2024-07-31，評分季 2021/22–2023/24）＋凍結 TabICL F2 `p_top3` 混合（`model_blend.deltas` ＋ `hkjc_model_blend.json`：`a=0.18444966, b=0.76332454, beta0=1.2664890248583673, clip=1e-4`）。2020/21 季冇 TabICL 預測，評分時照保留純引擎 `sd.jsonl` 原分作 v5.2 校準基準。

## 3. 候選設計（每平台一套 ① 主判 ＋ ② 分拆解釋）

### 澳洲（AU）
- **Colab 守門注意**：`colab_queue.DOMAIN_COLUMNS['au']` 唔收 `p_win`，**唔改檢查閘**。所以 Colab 單（`domain: "au"`, `holdout_after: "2026-11-23"`）只上載白名單欄（`race_id,date,horse_no,finish_pos,ability,m_*,f_*`；走 `horse`、走 `sp`、每檔 < 8 MB），喺雲端跑純引擎 walk-forward 重擬（頭 60 賽日打底、每 14 曆日一折，同 EXP-20261224-61 同一批折）。
- **① H1 主判（`joint_engine_then_blend`）**：全部 21 個 `f_*` leaf 一起放開（訓練段零變異欄自動鎖喺 `v0`），以 `offset = ability - (60 + Σ v0·(f-60))` 固定其他加成同 2dp 捨入誤差，最小化場內頭馬負對數似然＋`λ Σ ((w - v0)·sd)²`（`λ` 由訓練段內 3 塊 2 折時間前推揀，同分取最大 `λ`），之後再用官方凍結 TabICL 混合公式混埋 `p_win`。
- **本機補充（次要診斷，唔替代 H1）**：`joint_on_blend_local` —— 喺本機將凍結 TabICL 混合項作為固定 offset 重擬全部 `f_*` leaf（同一批折、同一個 `refit_core`）。
- **對照欄（只作參考）**：`dim_only`（只放開 8 個 `m_*` 維度，向 `MATRIX_WEIGHTS` 收縮）。
- **② 分拆（只作解釋，唔另判）**：逐維度 `free_<dim>` 只放開嗰一維屬下嘅 leaf（連已映射報告 leaf），其餘鎖喺 `v0`。

### 香港（HKJC）
- **Colab 單**（`domain: ""`, `holdout_after: "2024-07-31"`）：上載 dev CSV（2020-09-01 → 2024-07-31；冇賠率、冇 SP、每檔 < 8 MB），包含 `tabicl_p`（TabICL F2 模型機率：2020/21 季尾 30% `oof` ＋ 2021/22–2023/24 逐季向前 `test`）。
- **① H1 主判（`joint_on_blend`）**：只改非初出馬（`debut == 0`；初出馬保持原分，同 EXP-20261216-13），基底 = 全部 17 個 `f_*` leaf ＋ `m_distance_fit`（18 個非冗餘欄；`offset = raw - (60 + Σ v0·(x-60))`，零改動誤差 < 1e-6）。固定 TabICL 混合 offset，每季擴窗、季內每 20 賽日重擬（訓練日期嚴格 < 預測日），`λ` 由訓練段內 2 折時間前推揀。
- **對照欄（只作參考）**：`joint_engine_then_blend`（唔放 TabICL offset、用齊 2020/21 全季訓練，再混合 TabICL）、`dim_only`（只放開 9 個 `m_*` 維度）。
- **② 分拆（只作解釋，唔另判）**：逐維度 `free_<dim>` 只放開嗰一維屬下 leaf（`distance_fit` 對應 `m_distance_fit`），固定 TabICL offset。
- **已知重播口徑限制**：`form_line` 同 live 唔完全一樣（沿用 EXP-20261216-13 註記）；腳本提供 `--fix-formline` 作敏感度重跑，但主判照登記全部放開並向現行權重收縮。

## 4. 判決規則（寫死，只判一次）

- **AU 主尺**：`au_logloss_ruler.evaluate(base_blended, cand_blended, version="v2")`（正式 v2：Δlog-loss 95% CI 上界 < 0、AUC 下界 > −0.0015 且 Gold／Good 點估計 > −1.0pp、好過 95% 場內洗牌 null）＋ `market_ruler.py --platform au --price sp`。
  - ⚠️ **計分窗**：混合預測共 50 個賽日、2,203 場；正式尺扣 20 日打底後實際計 30 日（剛好等於 `MIN_DAYS`），睇結果前已量。
- **HKJC 主尺**：`hkjc_replay_compare_v5.py <base.jsonl> <cand.jsonl> --window dev --null 200`（官方 v5.2 四季 dev：2020/21 校準、2021/22–2023/24 計分）＋ `market_ruler.py --platform hkjc --window dev`。
  - 另印 **兩季同口徑校準診斷**（2021/22 已混合段校準 → 2022/23–2023/24 計分），免得 2020/21 純引擎尺度同混合尺度撈埋。
- **多重比較（Holm，m = 2）**：只針對兩個主假設 `{AU joint_engine_then_blend, HKJC joint_on_blend}` 嘅單邊 bootstrap p 值（`H0: Δlog-loss ≥ 0`），按家族 α = 0.05 做 Holm–Bonferroni 校正；同時要求該平台正式尺護欄全過、同市場差距唔變大（追市場點估計 ≤ 0）或市場尺 B PASS。
- **功效預估（睇結果前跑）**：`judge_au.py --power`（拒絕 `--pred`）同 `judge_hkjc.py --power` 用 `shared_racing/scripts/power_precheck.py` 口徑，喺只讀底上估最小可偵測效應。
- **② 分拆**：明確標示「只作解釋，唔另判」，唔入 Holm 家族。

## 5. 上線限制同已知風險

- 呢段 dev 數據（尤其 AU 2026-10-19 → 11-23）已被多次檢視，**即使 PASS 都唔等於全新未見證據**；最終任何權重調整必須經過新賽日驗證同 Kelvin 批准。
- 唔准用結果事後揀 `λ` 網格、刪減維度或者將 `dim_only`／某個 `free_<dim>` 升格做主判。

## 6. 入隊前核對（未睇任何候選結果）

- 香港底：`hkjc-surface-credit-20261222/v2/base.jsonl`＋`retest3/draw_SD.jsonl`（3,323 場、40,036 匹；TabICL 覆蓋 82.6%，2020/21 季本來冇）；TabICL 用 `tabicl-v2-20261222`。
- 澳洲底：`au-mix-rejudge-20261224/full/features.csv.gz`（4,748 場打包）＋`au-tabicl-20261222/full_v2/labels.csv.gz`＋`au-mix-rejudge-20261224` 預測。
- 引擎比重、公式、混合參數同現行 registry 逐項一致；還原誤差 <1e-6；兩個包過上傳守門，冇賠率欄。
- 功效預估（2pp、覆蓋 50%）：香港 PASS 60%，屬邊緣；**澳洲 PASS 0%（50 個混合賽日，計分得 30 日）→ 照合約 §6 唔開**，等計分日夠再重新登記。所以「唔過」只可以講未分到，唔等於比重冇得改善。
- 因為澳洲唔開，家族只剩香港 `joint_on_blend` 一個主假設（m=1），上文 Holm m=2 作廢；呢個改動喺任何候選結果出現之前寫低。

## 7. 結果（香港，2026-12-28 晚，只判一次）

- Colab 單 `hkjc-refit-20261228b`。第一次入隊（`hkjc-refit-20261228`）因為腳本唔收 Colab 自動加嘅 `-f` 參數，未計算就停；改用寬鬆讀參數後重新入隊，候選、數據同判決規則冇改。
- 正式尺 v5.2（2,488 場、264 日）：Δlog-loss **+0.00012 [−0.00024, +0.00046]**（正＝較差）；場內 AUC −0.0004 [−0.0015, +0.0008]；Gold +0.44pp [−0.12, +1.00]；Good −0.20pp [−0.73, +0.32]；首選贏 +6 場 [−5, +18]；頭二 PL +0.0019 [−0.0002, +0.0040]。
- 同市場差距：**每場 +0.00327 [+0.00107, +0.00544]，顯著變闊**（3,042 場、332 日；三段入面兩段變差）。
- 兩季同口徑診斷 −0.00019 [−0.00057, +0.00018]，跨零。
- **判決：REJECT。** 混合排名底上將引擎全部比重一次過重擬冇改善，仲離市場遠咗；現行比重保留。
- 限制：功效只有 60%，所以唔可以講「比重冇得改善」，只可以講呢個做法唔得。舊基準冇引擎指紋，所以唔可以當係對現行正式版嘅逐分重現。
- `dim_only` 同逐維度分拆只作解釋，唔准事後升格做主判。澳洲維持未開，等混合賽日夠再登記。
