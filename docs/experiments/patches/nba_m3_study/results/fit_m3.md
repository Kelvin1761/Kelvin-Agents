# 修訂 4：M3 dev 診斷

**不能判決**：歷史缺陣係箱面代理而非 21:00 Out；dev 沒有市場 ledger 腿，MS2 無法計算。

```json
{
  "returning_candidate": true,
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
      "rank": 6,
      "coef": [
        0.025491078888711816,
        -0.36540097122241216,
        0.014113701777138905,
        1.1915777197139936,
        -0.011934847378657536,
        -0.03438467863414674
      ]
    },
    {
      "fold": 3,
      "train": 5398,
      "test": 3452,
      "train_end": "2026-01-11",
      "test_start": "2026-01-12",
      "rank": 6,
      "coef": [
        0.03402878968904786,
        0.560737193704009,
        0.03087875695942381,
        -0.3429052631463967,
        -0.012977282619768027,
        -0.04247479684885908
      ]
    }
  ],
  "all": {
    "n": 6783,
    "days": 55,
    "mean": -0.03208854127153853,
    "ci": [
      -0.0508166008601999,
      -0.012879716081050254
    ]
  },
  "affected": {
    "n": 1849,
    "days": 53,
    "mean": -0.11771583312322653,
    "ci": [
      -0.18617919539436933,
      -0.0424397334274624
    ]
  },
  "ms2": {
    "n": 0,
    "ci": null,
    "status": "unavailable: no dev ledger production legs"
  },
  "verdict": "NOT EVALUABLE: historical Out is a proxy; no dev market ledger legs",
  "limitations": [
    "First fold has no prior season training and is excluded.",
    "Box-score DNP/unlisted is not 21:00 Out; unlisted uses future return.",
    "M2 was fit on all dev.",
    "No spec for coefficient estimator or role interaction encoding; OLS without intercept, bench interaction assumed."
  ]
}
```
