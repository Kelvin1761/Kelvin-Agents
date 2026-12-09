"""Development-only expanding, day-batched empirical Bayes outcome rates.

The caller supplies only permitted races and must validate the provenance of all
other columns. These rates do not make pre-existing replay leaves point-in-time.
"""
from collections import defaultdict

import numpy as np
import pandas as pd


def add_asof_rates(frame, groups, *, strength=20.0, prior=0.25):
    """Attach top-three rates from strictly earlier dates, never the current day.

    groups maps output names to sequences of categorical column names. Missing
    category values produce missing rates, rather than combining unrelated unknowns.
    A fixed prior is used before the first observation; subsequently the prior is
    the overall top-three fraction observed strictly before the current day.
    """
    if not np.isfinite(strength) or strength <= 0 or not 0 < prior < 1:
        raise ValueError("invalid prior or strength")
    needed = {"date", "finish_pos"} | {c for columns in groups.values() for c in columns}
    if not needed.issubset(frame.columns):
        raise ValueError(f"missing columns: {sorted(needed - set(frame.columns))}")
    data = frame.reset_index(drop=True).copy()
    if data["date"].isna().any():
        raise ValueError("missing dates")
    dates = pd.to_datetime(data["date"], format="%Y-%m-%d", errors="raise")
    if (dates != dates.dt.normalize()).any():
        raise ValueError("dates must be day precision")
    pos = pd.to_numeric(data["finish_pos"], errors="raise").to_numpy(float)
    if not np.isfinite(pos).all() or (pos < 1).any():
        raise ValueError("finish positions must be positive and known")
    winners = (pos <= 3).astype(int)
    result = {name: np.full(len(data), np.nan) for name in groups}
    counts = {name: defaultdict(lambda: [0, 0]) for name in groups}
    keys = {}
    for name, columns in groups.items():
        if not columns:
            raise ValueError("empty group")
        values = data[list(columns)].to_numpy(object)
        keys[name] = [None if any(pd.isna(x) or str(x).strip() in ("", "-", "Unknown")
                                  for x in row) else tuple(str(x).strip() for x in row)
                      for row in values]
    total = successes = 0
    for day in sorted(dates.unique()):
        indexes = np.flatnonzero(dates.to_numpy() == day)
        base = successes / total if total else prior
        for name in groups:
            for i in indexes:
                key = keys[name][i]
                if key is not None:
                    n, wins = counts[name][key]
                    result[name][i] = (wins + strength * base) / (n + strength)
        # Updating only after every horse on the day prevents same-day leakage.
        for name in groups:
            for i in indexes:
                key = keys[name][i]
                if key is not None:
                    entry = counts[name][key]
                    entry[0] += 1
                    entry[1] += winners[i]
        total += len(indexes)
        successes += int(winners[indexes].sum())
    for name, values in result.items():
        data[name] = values
    data.index = frame.index
    return data
