"""Exact paired-day and payload contract checks."""
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

spec = spec_from_file_location("paired_recheck", Path(__file__).with_name("paired_recheck.py"))
p = module_from_spec(spec)
spec.loader.exec_module(p)


def test_swaps_do_not_treat_two_same_day_groups_as_independent():
    days = [[2, 2, 0, 0, 0], [2, 1, 1, 0, 0]]
    assert p.exact_swaps(days) == {"delta": 2, "nonzero_days": 1, "two_sided": 1.0}
    assert p.exact_swaps([[1, 1, 0, 0, 0]] * 2)["two_sided"] == .5
    assert p.exact_swaps([[1, 0, 0, 1, 0]])["two_sided"] == 1


def synthetic():
    tt = [[1, 1, 0, 0, 0]] * 2 + [[1, 0, 0, 0, 1]] * 173
    dt = [[1, 1, 0, 0, 0]] * 19 + [[1, 0, 1, 0, 0]] * 26
    dt += [[1, 0, 0, 1, 0]] * 25 + [[4, 0, 0, 0, 4]] * 178
    return {key: [row[:] for row in rows] + [[0]*5 for _ in range(352-len(rows))]
            for key, rows in (("tt", tt), ("dt", dt))}


@pytest.mark.parametrize("fault", ["private", "label", "day", "float", "total", "part", "length"])
def test_counts_only(fault):
    data = deepcopy(synthetic())
    p.validate(data)
    if fault == "private":
        data["tt"][0].append("private")
    if fault == "label":
        data["extra"] = []
    if fault == "day":
        data["dt"].pop()
    if fault == "float":
        data["tt"][0][0] = 1.0
    if fault == "total":
        data["tt"][0] = [1, 0, 0, 1, 0]
    if fault == "part":
        data["dt"][0][0] = 2
    if fault == "length":
        data["dt"][0] = [16, 16, 0, 0, 0]
    with pytest.raises(ValueError):
        p.validate(data)
