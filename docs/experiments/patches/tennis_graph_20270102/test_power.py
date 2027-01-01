"""開閘之前只測舊依據、界線及功效，唔生成候選。"""
import copy
import runpy
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent


@pytest.fixture
def power():
    return runpy.run_path(str(HERE / "power.py"))


def sample():
    days = ["2023-04-01", "2023-04-10", "2023-04-30", "2023-05-01",
            "2023-05-14", "2023-09-01", "2023-12-31"]
    meta = [(i, d, "ATP", "CHALLENGER") for i, d in enumerate(days, start=1)]
    meta.append((8, "2023-05-01", "WTA", "UNKNOWN"))
    walk = [(i, d) for i, d, _, _ in meta if i != 1]
    old = dict(days=list(range(1, 7)), n=[1, 1, 2, 1, 1, 1], date_from=days[1],
               sums={"A": [1, 1, 1, 1, 1, 1], "M": [1, 1, 1.01, .99, .95, 1.]})
    return meta, walk, old


def test_population_and_rerun(power):
    meta, walk, old = sample()
    report = power["assess"](meta, walk, old)
    assert report["rows"] == 5 and report["days"] == 4
    assert report["tour"] == {"ATP": 4, "WTA": 1}
    assert report["tier"]["UNKNOWN"] == 1 and report["tier"]["ITF"] == 0
    assert (report["first"], report["last"]) == ("2023-05-01", "2023-12-31")
    assert report == power["assess"](reversed(meta), reversed(walk), old)
    assert report == power["assess"](meta + [(9, "2024-01-01", None, None)],
                                     walk + [(9, "2024-01-01")], old)
    changed = copy.deepcopy(old)
    changed["sums"]["M"][0] = 400
    assert report == power["assess"](meta, walk, changed)


@pytest.mark.parametrize("fault", ["missing", "duplicate", "changed_day", "self_conflict", "count",
                                    "absent_day", "ordinal", "loss", "missing_arm", "unknown_tour"])
def test_reject_bad_evidence(power, fault):
    meta, walk, old = sample()
    if fault == "missing":
        walk.pop()
    elif fault == "duplicate":
        walk.append(walk[0])
    elif fault == "changed_day":
        walk[0] = (walk[0][0], "2023-04-11")
    elif fault == "self_conflict":
        meta.append((meta[0][0], "2023-05-01", "WTA", "UNKNOWN"))
    elif fault == "count":
        old["n"][2] = 3
    elif fault == "absent_day":
        del old["days"][2]
    elif fault == "ordinal":
        old["days"][2] = old["days"][1]
    elif fault == "loss":
        old["sums"]["M"][2] = float("nan")
    elif fault == "missing_arm":
        del old["sums"]["M"]
    else:
        meta[-1] = (*meta[-1][:2], "XXX", meta[-1][-1])
    with pytest.raises(ValueError):
        power["assess"](meta, walk, old)


def test_known_signal_and_paired_scale(power):
    meta, walk, old = sample()
    report = power["assess"](meta, walk, old)
    counts = [2, 1, 1, 1]
    diffs = [-.01, .01, .05, 0]
    mu = sum(diffs) / sum(counts)
    se = (4 / 3 * sum((s - mu*n)**2 for s, n in zip(diffs, counts)))**.5 / 5
    assert report["se"] == pytest.approx(se)
    assert report["ideal_pass"] == pytest.approx(NormalDist().cdf(.001/se - NormalDist().inv_cdf(1-.05/3)))
    assert not report["proceed"]
    old["sums"]["M"] = [1 + (v-1) / 1000 for v in old["sums"]["M"]]
    assert power["assess"](meta, walk, old)["proceed"]


def test_missing_uncertainty_does_not_open_gate(power):
    meta, walk, old = sample()
    old["sums"]["M"] = old["sums"]["A"].copy()
    with pytest.raises(ValueError, match="uncertainty"):
        power["assess"](meta, walk, old)


def test_original_daily_folds_include_14_exclude_13_and_same_day():
    dates = np.array(["2023-04-01", "2023-04-16", "2023-04-17", "2023-04-18",
                      "2023-05-01", "2023-05-01", "2023-05-02"], dtype="datetime64[D]")
    ranks = np.unique(dates, return_inverse=True)[1]
    original = runpy.run_path(str(HERE.parent/"tennis_tree_20261226/remote.py"),
                              init_globals={"START_DAY": dates, "np": np})
    _, folds = original["daily_folds"](ranks, np.ones(len(ranks), dtype=bool))
    train, _ = next((tr, te) for tr, te in folds if te[4])
    assert train.tolist() == [True, True, True, False, False, False, False]
