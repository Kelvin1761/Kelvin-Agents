"""Deterministic synthetic workload. Wall time and RSS vary by host and load."""

import resource
import sys
import time

import numpy as np
import pandas as pd

from remote import FEATURES, predict


def benchmark():
    rng = np.random.default_rng(20261229)
    dev = np.repeat(pd.date_range("2026-08-05", periods=110).strftime("%Y-%m-%d"), 420)
    days = np.concatenate([np.repeat("2026-07-01", 8600), dev])
    index = np.concatenate([np.arange(8600), np.tile(np.arange(420), 110)])
    race_id = [f"{d}|Synthetic|{i // 10 + 1}" for d, i in zip(days, index)]
    data = pd.DataFrame(
        dict(
            date=days,
            race_id=race_id,
            horse_no=index % 10 + 1,
            finish_pos=rng.integers(1, 11, len(days)),
            label_from=days,
            label_until=None,
        )
    )
    for col in FEATURES:
        data[col] = rng.normal(size=len(days))
    start = time.monotonic()
    output = predict(data, "stability")
    if len(output) != 46200:
        raise ValueError("synthetic roster mismatch")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        source="synthetic",
        seed=20261229,
        dimension="stability",
        historical_rows=8600,
        dev_rows=len(output),
        days=110,
        seconds=round(time.monotonic() - start, 2),
        peak_rss_bytes=rss if sys.platform == "darwin" else rss * 1024,
    )
