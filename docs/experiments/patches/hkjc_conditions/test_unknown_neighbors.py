from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unknown_neighbors as study


def examine(draws, table, seen):
    field = [dict(id=str(i), draw=d) for i, d in enumerate(draws)]
    row = dict(date="2022-05-01", group=study.study.adjacent(field[1], field, "2022-05-01", table))
    return study.features(row, field[1], field, table, seen)


def test_missing_reasons_are_disjoint_without_promoting_same_day_form():
    draws = [1, 2, 3]
    table = {"horses": {"1": [["2022-01-01", .1], ["2022-02-02", .1]],
                        "0": [["2022-05-01", .2]]}}
    seen = {"1": "2022-01-01", "0": "2022-05-01", "2": "2021-11-02"}
    assert examine([None, 2, 3], table, seen)["reason"] == "draw"
    assert examine([1, 3, 5], table, seen)["reason"] == "empty"
    result = examine(draws, table, seen)
    assert result["own"] and result["other_missing"] == 2 and result["reason"] == "unseen"
    seen["0"] = "2022-01-01"
    assert examine(draws, table, seen)["reason"] == "no_valid"
    table["horses"].update({"0": [["2022-01-01", .1]], "2": [["2021-11-02", .1]]})
    assert examine(draws, table, seen)["reason"] == "one"
    table["horses"]["0"].append(["2022-03-01", .1])
    assert examine(draws, table, seen)["reason"] == "known"
    seen["0"] = "2022-06-01"
    with pytest.raises(ValueError):
        examine(draws, table, seen)


def test_exact_match_cannot_borrow_unmatched_fields_or_use_empty_contrasts():
    r = dict(date="2022-01-01", season="a", unknown=False, own=True, other_missing=2,
             size=14, band="low", p=.3, win=1, reason="known")
    s = {**r, "date": "2022-01-02", "unknown": True, "win": 0, "p": .2, "reason": "unseen"}
    a = study.report([r, s, {**s, "size": 13, "date": "2022-01-03"}])
    assert a["exact"]["races"] == 2 and a["basic"]["races"] == 3
    assert a["exact"]["difference"] == pytest.approx(.9)
    assert a["exact"]["defined"] == 1
    assert study.report([s])["exact"]["omit_day"] is None
