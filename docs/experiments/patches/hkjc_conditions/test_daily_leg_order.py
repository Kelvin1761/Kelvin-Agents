import math
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import daily_leg_order as daily


def test_rank_and_equal_stake_algebra():
    values, diff = daily.outcomes([3, 2, 0])
    assert values == [3, 2, 0, 2.5, 6, 5 / 3, 0]
    assert diff == [.5, 2, 3.5]
    values, diff = daily.outcomes([0, 1, 3])
    assert diff == [-1, -2, -.5] and values[-1] == 0
    stats = daily.metrics([values, daily.outcomes([8, 2, 0])[0]])
    assert stats["first"]["without_peak"] == -1
    assert stats["second"]["profit_days"] == 1


@pytest.mark.parametrize("bad", [[3, 1], [1, 1, -1], [0, True, 2], [math.inf, 5, 4]])
def test_invalid_return(bad):
    with pytest.raises(ValueError):
        daily.outcomes(bad)


def inputs():
    dates = ["2023-10-01", "2023-10-08"]
    chosen = {day: [(-4, 7, 5), (-3, 1, 2), (-1, 5, 8)] for day in dates}
    info, gross = {}, {}
    for day, selections in chosen.items():
        for _, race, horse in selections:
            key = day, race
            info[key] = dict(horse=horse)
            gross[key] = {}
            for m in daily.MARKETS:
                info[key][m] = dict(hit=True, result_verified=True, payout_verified=True)
                gross[key][m] = 3
    return chosen, info, gross


def test_bad_market_excludes_whole_day_with_partial_bounds():
    chosen, info, gross = inputs()
    key = ("2023-10-08", 1)
    del info[key]["PLA"], gross[key]["PLA"]
    days, stats, _, gaps, _ = daily.evaluate(chosen, info, gross)
    assert np.isnan(days[1]).all() and not np.isnan(days[0]).any()
    assert stats["WIN"]["first"]["days"] == stats["PLA"]["first"]["days"] == 1
    assert gaps["PLA"][1]["unknown"] == 1 and gaps["WIN"][1]["hit"] == 1


@pytest.mark.parametrize("bad", ["runner", "payout", "duplicate", "order", "price"])
def test_conflict_is_not_missing(bad):
    chosen, info, gross = inputs()
    key = ("2023-10-08", 1)
    if bad == "runner":
        info[key]["horse"] = 99
    if bad == "payout":
        gross[key]["PLA"] = 0
    if bad == "duplicate":
        chosen[key[0]][2] = chosen[key[0]][1]
    if bad == "order":
        chosen[key[0]].reverse()
    if bad == "price":
        del gross[key]["PLA"]
    with pytest.raises(ValueError):
        daily.evaluate(chosen, info, gross)


def test_missing_dates_drop_from_denominator_not_calendar():
    matrix = np.ones((32, 6))
    matrix[5, :] = np.nan
    assert daily.interval(matrix, 8, reps=555) == [[1., 1., 1.]] * 6
    matrix[6, 0] = np.nan
    with pytest.raises(ValueError):
        daily.interval(matrix, 8, reps=555)


def test_prior_published_table_uses_exact_currency_totals():
    prior = Path(__file__).resolve().parents[2] / "EXP-20261220-192.md"
    lines = prior.read_text(encoding="utf-8").splitlines()
    rows = [line.strip("|").split("|") for line in lines if line.startswith("| 合共 342 日 |")]
    assert len(rows) == 1
    expected = [f"{100 * (n / 342 - 1):.2f}%".replace("-", "−")
                for market in ("WIN", "PLA") for n in daily.EXPECTED[market]]
    assert [cell.strip() for cell in rows[0][1:]] == expected
    assert f"`{daily.DIGEST}`" in "\n".join(lines)
