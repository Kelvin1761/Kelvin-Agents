# EXP-20261203-01 修訂 8：dev 重擬合

MAE 差為 M3 − M2；負數代表 M3 較低。歷史缺陣屬箱面代理，不能代替上線判決。

```json
{
  "seed": 20261204,
  "bootstrap_reps": 2000,
  "fold_edges": [
    "2025-11-17",
    "2025-12-15",
    "2026-01-12"
  ],
  "folds": [
    {
      "fold": 0,
      "train": 0,
      "test": 0,
      "coef": null
    },
    {
      "fold": 1,
      "train": 0,
      "test": 2067,
      "coef": null
    },
    {
      "fold": 2,
      "train": 2067,
      "test": 3331,
      "train_end": "2025-12-14",
      "test_start": "2025-12-15",
      "rank": 4,
      "coef": [
        0.015827491804925712,
        0.03540425993125581,
        -0.017775045482968335,
        -0.03967806833551847
      ]
    },
    {
      "fold": 3,
      "train": 5398,
      "test": 3452,
      "train_end": "2026-01-11",
      "test_start": "2026-01-12",
      "rank": 4,
      "coef": [
        0.03321189000018879,
        0.03805315684249259,
        -0.017458385456660456,
        -0.05554402515649477
      ]
    }
  ],
  "all": {
    "n": 6783,
    "days": 55,
    "mean": -0.032061989146010175,
    "ci": [
      -0.05022896477754513,
      -0.013330112907170817
    ]
  },
  "affected": {
    "n": 1454,
    "days": 52,
    "mean": -0.1495711639459333,
    "ci": [
      -0.2428301042120606,
      -0.05870934482374797
    ]
  },
  "affected_definition": "any of the four features nonzero",
  "refit": {
    "features": [
      "first_game_out_pool",
      "first_x_bench",
      "returning_pool",
      "returning_x_bench"
    ],
    "coef": [
      0.027514906372074665,
      0.03695233609125593,
      -0.02783056019181529,
      -0.03789728988715299
    ],
    "fit_window": {
      "folds": [
        1,
        2,
        3
      ],
      "start": "2025-11-24",
      "end": "2026-02-08",
      "n": 8850
    },
    "bench_definition": "starter_minority_last5",
    "rule": "EXP-20261203-01 r8"
  },
  "limitations": [
    "Historical absence is a box-score proxy, not 21:00 Out; unlisted may use future return.",
    "M2 fitted on all dev; fold 0 has no rows and fold 1 has no prior training.",
    "Bench requires at least three prior appearances; otherwise interaction is zero.",
    "Bench is evaluated strictly before each absence or return event; with multiple events all must qualify.",
    "OLS without intercept; no ablation repeated."
  ]
}
```
