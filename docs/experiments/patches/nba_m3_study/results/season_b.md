# EXP-20261203-01 修訂 7：今季 (b) —— M3 對 M2 log-loss（重算）

母體：target_date >= 2026-11-01，ledger 每腿第一個開波前 production model_obs，有價有核實結算；ledger 腿 37,893，入帳 35,199 腿／30 日。
live 函數 commit c3466103e2eb74bd3150179f444ebf3cad003a96；係數檔 sha256 208dc2de809b。
M3 − M2 log-loss（負 = M3 較好），按日 bootstrap 2000、seed 20261205。

| 子集 | 點估計 | 95% CI | 腿數 | 日數 |
|---|---|---|---|---|
| 全部腿 | +0.00001 | [-0.00008, +0.00009] | 35,199 | 30 |
| 受影響腿（first／returning pool > 0） | +0.00017 | [-0.00162, +0.00310] | 1,287 | 10 |
| 機率真係郁咗嘅腿（p_m3 ≠ p_m2） | +0.00020 | [-0.00188, +0.00353] | 1,103 | 8 |

受影響腿特徵組成：{'first_only': 1287, 'returning_only': 0, 'both': 0}

## 一致性

- 重算 M2 vs ledger 記錄嘅 M2 機率（p_ms3，只 12-04 target 起有）：{'n': 447, 'max_abs_diff': 4.9752416902859586e-05, 'over_tol': 0, 'tol': 0.0001, 'settled_n': 0}
- 重放管線檢查（舊版 p_ms2／p_ms 重算 vs ledger，全部腿，用嚟證明由 snapshot 重算同當時 production 一致）：{'n': 26537, 'max_abs_diff': 4.999991454548644e-05, 'over_tol': 0, 'tol': 0.0001, 'settled_n': 24584}
- M3 特徵全零但 M3 ≠ M2（容差 1e-12）：{'n': 0, 'tol': 1e-12}
- 重建嘅 `teams` 特徵 vs snapshot 入面 production 記錄：{'packages': 229, 'worst_abs_diff': 0.0, 'packages_with_any_diff_gt_1e-9': 0, 'players_missing_in_reconstruction': 0}

## 剔除

{'unsettled': 2173, 'leg_not_rebuilt': 74, 'm3_history_unavailable_cache_miss(m2_consistency_only)': 447}

M2 production 已結算腿（有 ledger p_ms3 而且已結算）：0。其餘腿用重算 M2 做對照。
