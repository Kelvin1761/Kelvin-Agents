from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_class_drop as lab


def race():
    def row(n, p, grade):
        return dict(n=n, rank=n, p=p, finish=n, rating=59, prev=dict(grade=grade, rating=60),
                    prev2=dict(rating=62))
    field = [row(1, .375, 3), row(2, .25, 4), row(3, .25, 3), row(4, .125, 4)]
    return dict(grade=4, race=1, date="2023-11-10", runners=field)


def test_nearest_first_not_target_first_and_unique_members():
    e = race()
    def pairs(two, cap):
        return [(a["n"], b["n"]) for a, b in lab.pair(e, e["runners"][::2], two, cap)]
    assert pairs(True, True) == [(3, 2)]
    assert pairs(True, False) == [(3, 2), (1, 4)]
    e["runners"][1]["prev2"] = None
    assert pairs(True, True) == []
    assert pairs(False, True) == [(3, 2)]
    e["runners"][1]["prev"] = None
    assert pairs(False, False) == [(3, 4)]


def test_at_cap_and_target_does_not_win_both_outcomes():
    e = race()
    targets = e["runners"][:1]
    a, b = next(lab.pair(e, targets, True, True))
    record = lab.record(e, a, b)
    assert record["relative"] == pytest.approx(.6)
    assert record["diff"] == pytest.approx(.875)
    a["finish"] = 4
    r = lab.record(e, a, b)
    assert r["relative"] == 0
    assert lab.summary([record, r])["diff"] == pytest.approx(.375)
    assert lab.summary([])["diff"] is None


def test_calendar_preserves_clusters_seasons_and_absent_samples():
    days = ["2022-11-01", "2023-12-01"]
    rows = [dict(date=days[0], diff=1.), dict(date=days[0], diff=0.), dict(date=days[1], diff=-.1)]
    a = lab.calendar_ci(days, dict(a=rows, b=[]), trials=313)
    assert a["a"] == pytest.approx([.3, .3]) and a["b"] is None
    with pytest.raises(ValueError):
        lab.calendar_ci(days[1:], {"a": rows}, trials=1)
    with pytest.raises(ValueError):
        lab.calendar_ci(days + days, {"a": rows}, trials=1)
