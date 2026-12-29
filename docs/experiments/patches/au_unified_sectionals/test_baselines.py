import numpy as np
import pandas as pd
import pytest

import baselines as b
import sectionals as s


def entry():
    return dict(
        race_id="rid",
        horse_no=1,
        priors=["2026-08-02"],
        preday=False,
        **{arm + variant: [None] * len(s.feature_names(arm)) for arm in s.ARMS for variant in ("", "_older")},
    )


def test_packed_row_evidence_missing_duplicate_conflict_and_cutoff():
    e = entry()
    assert b.check_history(e, "2026-08-05") is None
    for priors in (["2026-08-03"], ["not-a-date"], ["2026-08-02"] * 2, ["2026-07-30", "2026-07-31"]):
        with pytest.raises(ValueError):
            b.check_history(dict(e, priors=priors), "2026-08-05")
    e["A"][0] = 1.0
    with pytest.raises(ValueError):
        b.check_history(dict(e, priors=[]), "2026-08-05")
    e["A"][0] = float("nan")
    with pytest.raises(ValueError):
        b.check_history(e, "2026-08-05")


def test_real_fold_recipe_trains_only_on_prior_winner_complete_races():
    panel = pd.DataFrame(
        [
            dict(
                date=f"2026-10-{day:02}",
                race_id=f"R{day}",
                horse_no=n,
                fold=fold,
                p_win=0.1 + 0.02 * n,
                finish_pos=n if day != 2 else np.nan,
                ability=45.0 + n,
            )
            for fold, day in [(0, 1), (0, 2), (1, 3), (2, 4)]
            for n in range(1, 5)
        ]
    )
    scores, weights = b.fold_scores(panel)
    assert sorted(scores["race_id"].unique()) == ["R1", "R3", "R4"]
    assert scores.loc[scores.fold == 0, "d11"].isna().all()
    changed = panel.copy()
    changed.loc[changed.fold == 2, "finish_pos"] = 5 - changed.loc[changed.fold == 2, "finish_pos"]
    actual, w = b.fold_scores(changed)
    assert w == weights and np.allclose(scores.d11, actual.d11, equal_nan=True)
    panel.loc[panel.fold == 1, "date"] = "2026-10-01"
    with pytest.raises(ValueError, match="future"):
        b.fold_scores(panel)
