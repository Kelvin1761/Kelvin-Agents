# EXP-20260929-02 — HKJC 沙田 Race Shape component shrink

- **日期**：2026-09-29
- **平台**：HKJC
- **狀態**：**ELIGIBLE REJECT；DRAW70 FORWARD SHADOW**
- **假設**：沙田現行 `55% draw + 25% fit + 20% trip` 對 fit／trip 信得過多；只將
  trip 一半向中性60收縮，可能保留 Gold 同時改善排序穩定性。
- **搜索過嘅舊記錄**：EXP-20260904-05/07、EXP-20260927-03/04、
  EXP-20260928-01/03/04/08/09。

## 預註冊 arms

初出馬、跑馬地、沙田 AWT 全部 no-op；只改沙田草地標準馬匹。外層 7D 權重不變。

| Arm | 沙田草地 race-shape | 身份 |
|---|---|---|
| baseline | `.55 draw + .25 fit + .20 trip` | 現役 |
| `trip_half` | `.55 draw + .25 fit + .10 trip + .10×60` | **唯一 eligible** |
| `fit_half` | `.55 draw + .125 fit + .20 trip + .125×60` | diagnostic ablation |
| `both_half` | `.55 draw + .125 fit + .10 trip + .225×60` | interaction diagnostic |
| `draw70` | `.70 draw + .15 fit + .15 trip` | diagnostic；測 draw 集中化 |

理由：draw 喺19/19 walk-forward folds正；fit係數接近0；raw trip 只有1/19正，但舊消融
完全剷 trip 令沙田 Gold 點估計跌，所以 eligible 只做保守一半收縮。唔再測已知令沙田
Gold跌1.55–2.58pp嘅 surface replacement，亦唔測 rejected 同日 position bias。

## 判決

- 唯一日期尾15%作 terminal；唔准用 terminal 揀 arm。
- `trip_half` Gold／Good 喺 dev 或 terminal 任一負數即 REJECT。
- primary 無回歸先睇 capture@5、competitive recall@5、NDCG@5；Stage-4 v2不改。
- 必報沙田草地、距離、field-size、course configuration cohort；AWT樣本不足不作公式。
- diagnostic arm 即使最好，本輪亦不可上線，只可凍結成下一個 hypothesis。

## Leakage contract

只用 immutable dataset 內賽前分數及已完成賽果作事後評估；候選不讀 odds、當場結果、
事後 incident、今仗預測跑法或未來統計。所有馬匹同場配對；無資料仍係中性60。

## 結果

語料 32 meeting／320 race／3,972 runner；沙田草地 194 場（dev 176、terminal 18）。

| Arm | ST Gold Δ | ST Good Δ | ST capture@5 Δ | ST NDCG Δ | Stage-4 |
|---|---:|---:|---:|---:|---|
| `trip_half` | −0.52pp | +1.55pp | +0.34pp | +0.16pp | **REJECT: dev Gold負** |
| `fit_half` | −0.52pp | 0.00pp | +0.69pp | +0.45pp | **REJECT: dev Gold負** |
| `both_half` | −1.03pp | +1.55pp | +0.86pp | +0.36pp | **REJECT: dev Gold負** |
| `draw70` | **0.00pp** | **0.00pp** | +0.34pp | +0.19pp | ranking evidence too weak |

`trip_half` 係唯一 eligible，按預註冊 primary 規則淘汰。三個 shrink arm 都顯示相同
trade-off：排序略升但 Gold 下跌，唔會改 production。

`draw70` 係唯一 Gold／Good 全樣本同 dev 都打和嘅 arm，但排名 CI 未過閘，而且原本只係
diagnostic。依規矩唔會事後升格上線；凍結成 `race_shape_st_draw70` forward shadow，最少
80 場 active 沙田草地先人工 Stage-4 review。AWT、HV、初出馬 no-op。

**決定**：`trip_half`／`fit_half`／`both_half` REJECT；`draw70` NEEDS FORWARD EVIDENCE。
production 沙田公式不變。

## 重跑

```bash
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3 \
  docs/experiments/patches/hkjc_sha_tin_shape_shrink.py \
  --dataset /tmp/hkjc_ranking_dataset_20260928_v2.csv \
  --output /tmp/hkjc_sha_tin_shape_shrink_20260929.json
```


## Forward Stage 4 人手覆核（2026-12-21，Claude Opus）

- 數據：10 個沙田賽日、86 場 active（2026-10-11_ShaTin → 2026-12-20_ShaTin），72 場頭五揀馬有變。按賽日配對 bootstrap 2,000 次（seed 20261221），只計 profile_applied 場次；來源 wongchoi-scheduler `hkjc_daily_auto/state/HKJC_Weight_RaceShape_V3_Prospective.json`。呢個係預先登記嘅 forward 窗，今次係唯一一次開（合約「Forward holdout 一個候選家族只開一次」）。同市場差距：shadow 冇記市場尺數據，未評估。
- Gold Δ +0.00pp（95% CI −3.16, +4.11）；Good Δ −1.16pp（CI −3.41, +0.00）；NDCG@5 +1.00pp（CI −0.57, +2.72）；頭三捕捉@5 +0.78pp（CI −0.73, +2.35）；冠軍 +2.33pp（CI 0.00, +5.95）。
- **判決：REJECT**。主指標 Gold／Good 冇改善，Good 點估計輕微變差；排名類改善全部 CI 跨零。建議停 shadow（Kelvin 知會，12-21 已 Telegram）。
