# DRAFT（總指揮請先跑 `python3 .agents/scripts/next_experiment.py` 攞正式編號再改名）：澳洲試閘備戰兩臂＋人造地一臂引擎候選（預先登記）

- **狀態**：**已寫入引擎（開關預設全關），待總指揮量度；未睇任何候選結果、唔改正式評分。**
- **平台**：AU。
- **來源**：
  - `EXP-20261227-01`（`au-dimpit-20261227-*`）：試閘備戰原始資料 PASS（純引擎底 −0.00486 [−0.00636, −0.00352]、混合底 −0.00287 [−0.00499, −0.00088]）；樹模型唔直接入引擎。
  - `EXP-20261224-25`（Colab `au-nf-synth-20261224`）：人造地因素判「值得再驗」−0.00053 [−0.00100, −0.00004]。
- **授權**：Kelvin 12-28 批「證實好過現行就先試上線」（預設關，總指揮收貨＋量度過關後先開，連 chip／tooltip「試上線・撤回監察中」＋撤回監察）。

## 候選設計（三個獨立環境變數開關，預設全部 `"0"`）

實作：`au_racing_engine/prep_candidates.py`（唔改 `LEAF_SPECS` / `MATRIX_FORMULAS` / `MATRIX_WEIGHTS` / `FEATURE_KEYS` / `OVERLAYS`）。

| 臂 | 開關環境變數 | 放入維度 | 簡單可解釋公式（固定未調參尺度） | 單一標準 / 備註 |
|---|---|---|---|---|
| **T1** | `WC_AU_TRIAL_PLACE_FRAC_CAND=1` | `preparation`（試閘備戰） | `delta_leaf = -20.0 × (trial_1_frac - field_mean)`（至少 2 匹有今輪試閘） | 同 `EXP-20261224-46` `au_hypothesis_forward._field_trial_1_frac` 完全同規則：只收 `fg_trials` 中日期嚴格大過 `fg_last_formal_date` 嘅課，取最新一課；名次不明唔退去再舊嗰課。唔用 `-21.17 / 0.0933` 避免撞 0/100 clip。 |
| **T2** | `WC_AU_TRIAL_RECENCY_CAND=1` | `preparation`（試閘備戰） | `raw = min(n_prep, 3) + recency_bonus`（7–28日 +1.0、29–60日 +0.5、其他 0）；`delta_leaf = 5.0 × (raw - field_mean)`（至少 2 匹有今輪試閘） | 全部只用 `fg_trials` 現有欄位（`date`），唔改 `fg_trials` schema；防線 `days_1 <= 0` 直接拒絕。 |
| **S1** | `WC_AU_SYNTH_CAND=1` | `track`（場地與地況適性） | 只限今日人造地：`Synth:` 完整紀錄 ≥1 戰 → `40.0 × ((places + 20×0.30)/(starts + 20) - 0.30)`；否則若上仗草地且 `Synth:` 0 戰 → `−2.0` leaf 分。草地日唔郁（+0）。 | 收縮 `K=20, prior=0.30` 同 `EXP-20261224-25` 一致；尺度 `40.0` 同 `track_going.DISTANCE_SCALE` 一致。表面判定重用 `normalise_synthetic_going` + `_surface_kind`。 |

> **註（未讀到 `-01` 逐組拆走明細）**：寫手工作區讀唔到 `~/WongChoiData/WongChoiControl/colab_queue/{results,judges}/au-dimpit-20261227-*`。如果 `-01` 逐組拆走結果主要靠 `runs`（`z_spell_days`／`z_spell_run_no`）或者 `debut`（`z_debut_*`）而唔係 `trial`，請總指揮喺開跑前先睇 `summarize_dimpit_01.py` 輸出再決定 T1/T2 跑唔跑或要唔要 `--skip`。

## 判法（跑之前寫死，唔准換窗換指標救）

1. **只用 dev 期**（`date <= 2026-11-23`），唔開 holdout。`eval_candidates.py` 會直接拒絕任何 `> 2026-11-23` 嘅日期。
2. **底一律係現行正式排名（混合分）**：`mix_cand = base_mix + (cand_engine - base_engine)`；另報純引擎底（診斷用，唔計主判）。
   - **限制**：呢度係將引擎候選差值疊加到凍結混合分，唔係重訓 TabICL；過關後如果諗住正式入混合，要另外驗證 TabICL 內加入該特徵。
3. **尺**：
   - `au_logloss_ruler.py` `version="v2"`、`nnull=200`（seed 0）
   - `market_ruler.py` `--price sp`（如有 BSP 亦加 `--with-bsp`），要求 `gap_change <= 0`
4. **Holm 分母固定 = 3**（T1、T2、S1；跳過／缺臂 p 當 1.0）。
5. **PASS 條件（全部要齊）**：
   - 混合底正式尺 v2 `PASS`
   - `Holm(3) < 0.05`
   - 市場尺 SP `gap_change <= 0`
   - 其餘一律 `FAIL`，唔開開關、唔調尺度救。

## 總指揮順次跑指令

```bash
# 0. 先睇磁碟（≥10GB）同外置碟掛載，並攞正式編號
df -h /System/Volumes/Data
ls -d "/Volumes/Kelvin Hardisk 1/WongChoi-Archive"
python3 .agents/scripts/next_experiment.py

# 1. 整理 EXP-20261227-01 完整明細（補入 EXP-20261227-01-au-dimpit.md）
python3 docs/experiments/patches/au_dimpit_candidates_20261228/summarize_dimpit_01.py \
  ~/WongChoiData/WongChoiControl/colab_queue/results/au-dimpit-20261227-*/dimpit.json

# 2. 準備外置碟 scratch
SCRATCH="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-dimpit-cand-20261228"
mkdir -p "$SCRATCH"
export TMPDIR="$SCRATCH"

# 3. 跑單元測試（確認預設全關零飄移＋T1/T2/S1 行為）
pytest .agents/skills/au_racing/au_wong_choi_auto/tests/test_prep_candidates.py -q
python3 .agents/skills/shared_racing/scripts/golden_scoring.py --platform au
# ↑ 會報新增咗 `prep_candidates.py:<骨架>`；確認預設 scoring_golden 120 匹馬完全一致後，由總指揮決定是否 --record-constants。

# 4. 全量重評（四份：BASE、T1、T2、S1；全部隔離環境變數，唔郁 live）
DUMP=.agents/skills/au_racing/au_wong_choi_auto/scripts/au_dump_engine_leaves.py
python3 "$DUMP" --out "$SCRATCH/base.json"
WC_AU_TRIAL_PLACE_FRAC_CAND=1 python3 "$DUMP" --out "$SCRATCH/t1.json"
WC_AU_TRIAL_RECENCY_CAND=1    python3 "$DUMP" --out "$SCRATCH/t2.json"
WC_AU_SYNTH_CAND=1            python3 "$DUMP" --out "$SCRATCH/s1.json"

# 5. 正式尺 v2（底 = 現行混合分）＋ 市場尺 SP（＋可選 --with-bsp）＋ Holm(3)
python3 docs/experiments/patches/au_dimpit_candidates_20261228/eval_candidates.py \
  --base-engine "$SCRATCH/base.json" \
  --base-mix <現行混合分 dump json 或 aumix.csv> \
  --cand-t1 "$SCRATCH/t1.json" \
  --cand-t2 "$SCRATCH/t2.json" \
  --cand-s1 "$SCRATCH/s1.json" \
  --nnull 200 \
  --out "$SCRATCH/eval.json"
```

## 試上線後撤回監察登記（**只限 PASS 兼總指揮決定開開關嗰個臂先加**）

撤回監察腳本已寫好：`.agents/skills/au_racing/au_wong_choi_auto/scripts/au_dimpit_rollback_forward.py`（預設未掛入 `FORWARD_TESTS`，因為 `test_au_h1_forward.py:282` 鎖住 `ready_from_status` 白名單）。

邊個臂過關開咗開關（例如 T1，開跑日 `YYYY-MM-DD`），總指揮喺 `au_daily_auto/au_forward_tracker.py` 嘅 `FORWARD_TESTS` 加對應嗰行（同時喺 `test_au_h1_forward.py` 嘅 `allowed` set 加該 `experiment`）：

```python
ForwardTest("trial_place_frac_live", "試閘名次比例 T1 試上線撤回監察", "EXP-20261227-01-T1",
            "status_file", 1000, "場",
            "要同時夠 20 個賽日同 1,000 場；au_dimpit_rollback_forward.py 用 log-loss 尺 v2 判一次並凍結；"
            "rollback_recommended=true 就建議 WC_AU_TRIAL_PLACE_FRAC_CAND=0（要你決定）",
            status_file="au-dimpit-rollback-T1.json", ready_from_status=True),
```

（T2 對應 `WC_AU_TRIAL_RECENCY_CAND=0` / `au-dimpit-rollback-T2.json`；S1 對應 `WC_AU_SYNTH_CAND=0` / `au-dimpit-rollback-S1.json`。）

## 結果（待總指揮填）

| 臂 | 混合底 Δlog-loss [95% CI] | 純引擎底 Δlog-loss [95% CI]（診斷） | Holm(3) p | SP gap_change | 判決 |
|---|---|---|---:|---:|---|
| T1 | 待跑 | 待跑 | 待跑 | 待跑 | 待判 |
| T2 | 待跑 | 待跑 | 待跑 | 待跑 | 待判 |
| S1 | 待跑 | 待跑 | 待跑 | 待跑 | 待判 |
