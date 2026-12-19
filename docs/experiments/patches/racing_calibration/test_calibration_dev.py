"""All examples are synthetic. No files other than test fixtures are used."""
import copy
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import calibration_dev as C


def race(n=7, d=0):
    return {"meeting": f"Track-{d}", "date": (date(2026, 8, 5) + timedelta(days=d)).isoformat(),
            "race": 1, "field": n,
            "rows": [{"name": "Runner" + str(i), "n": i+1, "ability": float((i+2*d) % n),
                      "pos": ((i+d) % n) + 1} for i in range(n)]}


def fit():
    return {"n_days": 20, "status": "ok", "a": -.1, "alpha": .05, "gamma": 1.,
            "beta_win": .06, "fit_until": "2026-08-04"}


def test_pin_before_data_read_and_range(tmp_path):
    f = tmp_path / "fake.json"
    f.write_text("[")
    with pytest.raises(ValueError, match="frozen"):
        C.load_dev(f, "hkjc")
    with pytest.raises(ValueError, match="outside"):
        C.validate([race(d=111)], "au")
    with pytest.raises(ValueError, match="duplicate race"):
        C.validate([race(), race()], "au")


@pytest.mark.parametrize("key,bad,reason", [
    ("pos", 2, "finish"), ("pos", 99, "finish"), ("n", 0, "runner"),
    ("name", "RUNNER1 ", "name"), ("ability", float("nan"), "score")])
def test_reject_field_without_assumptions(key, bad, reason):
    f = race()
    f["rows"][0][key] = bad
    rows, rejected = C.validate([f], "au")
    assert not rows and rejected == {reason: 1}


@pytest.mark.parametrize("platform,size,places", [
    ("au", 4, [1]), ("au", 5, [1, 2]), ("au", 7, [1, 2]), ("au", 8, [1, 3]),
    ("hkjc", 4, [1, 2]), ("hkjc", 6, [1, 2]), ("hkjc", 7, [1, 3])])
def test_place_definition_and_coherence(platform, size, places):
    seq = C.estimate(race(size), fit(), fit(), platform)
    assert [k for k, p in seq] == places
    for k, p in seq:
        assert abs(p.sum() - k) < 1e-8 and np.all(p >= seq[0][1])


def test_reject_same_day_fit_and_outcomes_do_not_control_estimates():
    f = race()
    for i in (0, 1):
        param = [fit(), fit()]
        param[i]["fit_until"] = f["date"]
        with pytest.raises(ValueError, match="boundary"):
            C.estimate(f, *param, "au")
    switched = copy.deepcopy(f)
    for r in switched["rows"]:
        r["pos"] = 8 - r["pos"]
    for (_, a), (_, b) in zip(C.estimate(f, fit(), fit(), "au"), C.estimate(switched, fit(), fit(), "au")):
        assert np.array_equal(a, b)


def test_whole_day_excluded_and_aggregate_leader():
    items = [race(7+(i%3), i) for i in range(23)]
    r = C.evaluate(items, "au")
    assert r["test_days"] == 3
    assert r["summary"]["win"]["n"] == 24 and r["summary"]["win"]["races"] == 3
    assert r["summary"]["place2"]["races"] == 1
    assert r["summary"]["place3"]["races"] == 2
    assert abs(r["summary"]["win"]["prob"] - r["summary"]["win"]["rate"]) < 1e-9
    assert "Runner" not in str(r)
    assert r["summary"]["win"]["leaders"] == 3
    with pytest.raises(ValueError, match="insufficient"):
        C.evaluate(items[:20], "au")


def test_tied_leaders_and_boundaries():
    f = race(4)
    for r in f["rows"]:
        r["ability"] = 0
    stats = np.zeros(len(C.COLS))
    buckets = np.zeros((len(C.EDGES)-1, 3))
    C.accumulate(stats, buckets, f, 1, [0., .05, .15, .8])
    assert buckets[:, 0].nonzero()[0].tolist() == [0, 1, 3, 10]
    assert stats[7] == 0 and np.all(np.isfinite(stats))
