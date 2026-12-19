"""Small synthetic day totals. No race data and no GPU required."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cpu_check import verify
from resample import numeric_payload


def sample():
    daily = [[10, 2, 2, 1, 2, 1, 2, 2, 1, 1, 2, 1, 2],
             [4, 2, 2, 1, 1, 1, 1, 1, .75, 1, 1, 0, 0],
             [6, 3, 3, 1, 1, 1, 1, 1, .75, 1, 1, 0, 0]]
    return {
        "protocol": "EXP-20261220-07", "platform": "au", "descriptive_only": True,
        "groups": ["win", "place2", "place3"], "warmup": 20, "test_days": 90,
        "columns": "n p y sq ref_sq ll ref_ll leaders lead_p lead_y races winner_nll ref_winner_nll".split(),
        "day_totals": [deepcopy(daily) for _ in range(90)],
        "unrelated": ["never exported"],
    }


@pytest.mark.parametrize("value", ["5", True, float("nan"), float("inf"), -1, None, {}, 100001])
def test_reject_nonnumeric_or_out_of_range(value):
    payload = sample()
    payload["day_totals"][28][2][3] = value
    with pytest.raises(ValueError):
        numeric_payload(payload)


def test_check_boundary_and_market_consistency():
    payload = sample()
    assert numeric_payload(payload) == [[[10, -1, -1, 2, 0, 2, -1],
                                         [4, 0, 0, 1, -.25, 1, 0],
                                         [6, 0, 0, 1, -.25, 1, 0]]] * 90
    payload["day_totals"][1][1][2] = 3
    with pytest.raises(ValueError):
        numeric_payload(payload)
    payload = sample()
    payload["columns"].append("name")
    with pytest.raises(ValueError):
        numeric_payload(payload)


def test_cpu_blocks_drop_no_tail_and_fail_closed():
    totals = numeric_payload(sample())
    ref = {"days": 90}
    for size in ("1", "7"):
        ref[size] = {
            group + "_leader_error": {"quantiles": [value] * 3, "missing": 0}
            for group, value in [("win", 0), ("place2", -.25), ("place3", -.25)]
        }
    assert all(item["max_abs_pp"] == 0 for item in verify(totals, ref, draws=1024).values())
    ref["7"]["win_leader_error"]["quantiles"] = [float("nan")] * 3
    with pytest.raises(ValueError):
        verify(totals, ref, draws=1024)
