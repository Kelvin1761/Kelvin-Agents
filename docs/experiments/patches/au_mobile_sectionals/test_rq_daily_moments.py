from copy import deepcopy
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rq_daily_moments import aggregate, coefficients, cpu, direct
from rq_resample import validate


def pairs():
    for i in range(105):
        x = (i % 11)/200.
        y = (i % 4)/30.
        yield str(i), {"values": (x, x, x)}, {"values": (x, y, -x), "day": f"{i % 18:02d}"}


def test_full_stats_equal_direct_correlations():
    sample = list(pairs())
    table = aggregate(sample)
    validate(table)
    got = coefficients(np.sum(table, axis=0)[None, :])[0]
    assert got[:3] == pytest.approx(direct(sample))
    assert got[[0,2,4]] == pytest.approx([1, -1, 2])
    for sample in cpu(table, draws=64).values():
        assert sample["first_last"]["quantiles"] == pytest.approx([2, 2, 2])


@pytest.mark.parametrize("bad", ["x", float("inf"), float("nan"), -6.0, False, None])
def test_no_raw_or_invalid_payload(bad):
    rows = aggregate(list(pairs()))
    rows[1][4] = bad
    with pytest.raises(ValueError):
        validate(rows)


def test_wrong_population_and_moments():
    ok = aggregate(list(pairs()))
    for rows in (ok[:-1], ok + [ok[0]], [[1] * 16 for _ in range(18)]):
        with pytest.raises(ValueError):
            validate(rows)
    rows = deepcopy(ok)
    rows[0][5] = 1
    with pytest.raises(ValueError):
        validate(rows)
