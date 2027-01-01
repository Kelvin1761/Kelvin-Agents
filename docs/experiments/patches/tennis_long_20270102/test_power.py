import math

import pytest

from docs.experiments.patches.tennis_long_20270102 import power


def test_covariates_keep_both_boundaries_and_separate_unknown_and_wta():
    start, end = power.FIRST, power.LAST
    table = [
        ("1", start, "ATP", "ATP_250"), ("2", start, "ATP", "CHALLENGER"),
        ("3", end, "ATP", "UNKNOWN"), ("4", end, "WTA", "GRAND_SLAM"),
        ("5", "2021-07-05", "ATP", "ATP_500"),
    ]
    scoring = [(mid, day) for mid, day, _, _ in table[:4]]
    counts = power.cohorts(table, scoring)
    assert counts["primary"] == {start: 2}
    assert counts["all_atp"] == {start: 2, end: 1}
    assert counts["wta"] == {end: 1}
    assert counts["challenger"] == {start: 1}
    assert counts == power.cohorts(reversed(table), reversed(scoring))


@pytest.mark.parametrize("table,scoring", [
    ([], [("1", "2024-01-01")]),
    ([("1", "2024-01-01", "ATP", "ATP_250")], [("1", "2024-01-02")]),
    ([("1", "2024-01-01", "ATP", "ATP_250")] * 2, [("1", "2024-01-01")]),
    ([("1", "2024-01-01", "ATP", "ATP_250")], [("1", "2024-01-01")] * 2),
    ([("1", "2025-12-18", "ATP", "ATP_250")], [("1", "2025-12-18")]),
    ([("1", "2023-04-09", "ATP", "ATP_250")], [("1", "2023-04-09")]),
])
def test_bad_pairs_and_window_fail_closed(table, scoring):
    with pytest.raises(ValueError):
        power.cohorts(table, scoring)


def test_fixed_null_noise_positive_negative_controls_and_rerun():
    n = [12, 8, 12, 8]
    noise = power.historical_se([1, -1, 1, -1], n)
    assert noise > 0
    assert noise == power.historical_se([1, -1, 1, -1], n)
    base = power.sensitivity(n, n, noise)
    assert math.isclose(base["se"], noise)
    assert base["pass_probability"] < .5
    assert power.sensitivity(n, n, noise / 1000)["pass_probability"] > .99
    assert power.sensitivity(n, [2, 2, 2, 2], noise)["se"] > noise
    assert power.historical_se([12, 8, 12, 8], n) == 0


def test_mismatched_or_empty_sample_cannot_trigger_stop_or_pass():
    with pytest.raises(ValueError):
        power.historical_se([.1], [1, 2])
    with pytest.raises(ValueError):
        power.sensitivity([2, 4], [0, 0], .001)
