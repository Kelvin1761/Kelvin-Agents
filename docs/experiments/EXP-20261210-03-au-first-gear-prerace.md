# EXP-20261210-03 — AU 首次戴配備：賽前快照量度

- 只作描述，唔改入分、唔用 holdout。資料 `au-noise-20261113/BASE.json`（SHA256 `1d59b33592f1200b77054d4e5c7d47e11d42336fb25d6ded9fa3b3c0367f0bb8`），2026-08-05 至 2026-11-12。
- 揀快照同 `au_hyp_forward/fit_frozen.py`：`select_prerace_snapshot` 經 `prediction_snapshot_dir` 找最後一個嚴格早過首場 cutoff、含評分 CSV 嘅快照；逐匹讀 Logic `_data.gear_changes`。無快照／欄位不入比較；空字串當無變更，但資料源可能缺漏。首次配備逐項含 FIRST TIME，排除同一項含 OFF、Gelded、閹割；其他項仍可入組。
- 舊 `au_labels/measure.py` Facts 對應、同場 ability 排名（8+ 合併）× 場大小（≤7／8–11／≥12）平均頭三率作固定基準；賽日 cluster bootstrap 2,000，seed 7。基準 35,474 匹，兩版只比較有快照欄位嘅 27,095 匹；現存版本讀 Racecard Gear，缺 Racecard 時會當空白，可能低估現存 cohort。28 場無對應 meeting。

| 資料 | cohort 匹／日 | 預期／實際入三甲 | 剩餘 pp [95% CI] |
|---|---:|---:|---:|
| 賽前快照 | 3,430／66 | 30.13%／28.19% | −1.94 [−3.17, −0.72] |
| 現存 Racecard | 2,425／72 | 30.06%／27.51% | −2.56 [−3.98, −1.03] |

差 −0.62pp；1,375 匹分類不一致。差額並非洩漏因果估計：來源格式、欄位缺漏、抓取時點及不同 cohort 都可影響；快照本身係賽前封存，但未逐筆驗證其來源內容嘅首次可知時間。固定基準用同一批歷史結果估計；屬探索性線索，唔係前瞻證據。快照效應絕對值 1.938pp < 2pp，雖 CI 不跨零，未達指定門檻，故沒有跑功效估算，亦無登記 forward。應由總指揮決定是否再查缺漏與分類差異。

重現：
```bash
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/au_gear_prerace/measure.py '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-noise-20261113/BASE.json' docs/experiments/EXP-20261210-03-evidence/residuals.json
```

## 總指揮判決（Opus 2026-12-10）
唔開 arm。賽前快照版 −1.94pp（CI −3.17..−0.72）方向一致但未達預先定嘅 2pp 門檻；舊 −2.4pp 用現存 Racecard 會高估。效應細，留喺假設帳，等快照樣本多一倍再重量。
