"""Strict preparation and chronological partitions, synthetic only."""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rq_stage_transfer as st  # noqa: E402
from rq_partial_resample import validate  # noqa: E402


def cohort():
    rng = np.random.default_rng(77)
    start = date(2026, 8, 6)
    out = []
    for i in range(105):
        day = (start + timedelta(days=i % 18)).isoformat()
        old = rng.normal(size=3)*.02
        y = np.array([.4,-.1,.2])*old + rng.normal(size=3)*.02
        out.append((str(i), {"values": old}, {"day": day, "capture_day": day, "values": y}))
    return out


def test_aggregate_matches_direct_regression():
    rows = cohort()
    sums = st.moments(rows)
    validate(sums)
    np.testing.assert_allclose(st.direct(rows),st.conditional(np.sum(sums,axis=0)[None,:])[0],atol=1e-12)
    for val in (float("nan"),True,"source",None):
        broken = deepcopy(sums)
        broken[0][2] = val
        with pytest.raises(ValueError):
            validate(broken)
    with pytest.raises(ValueError):
        validate(sums[:-1])


def test_same_day_capture_and_missing_clocks_do_not_enter_training():
    pairs = cohort()
    later = pairs[5][2]["day"]
    for i, d in enumerate([later, None,"2024-01-01","2026-10-05"]):
        pairs[i][2]["capture_day"] = d
    train = st.train_before(pairs,later)
    assert train and not any(k in ("0","1","2","3","5") for k,_,_ in train)
    assert all(t["day"] <= t["capture_day"] < later for _,_,t in train)
    assert st.forecast(train[:18], [[0,0,0]]) is None
    assert st.forecast(train, [[0,0,0]]) is not None
    with pytest.raises(ValueError):
        st.forecast(train, [[0,0,0,1]])
    a = st.walk(pairs)
    assert a["eligible_days"] == 18 and a["tested_days"] == 13
    assert a["evaluated_pairs"] + a["skipped_pairs"] == 105
    assert set(a["errors"]) == {"mean","carry","own","others","all"}


def test_singular_or_degenerate_controls_are_not_replaced():
    rows = cohort()
    for _,prev,_ in rows:
        prev["values"][1] = prev["values"][2]
    assert st.forecast(rows, [[0,0,0]]) is None
    assert st.direct(rows)[0] is None
    assert st.walk(rows)["tested_days"] == 0
