"""Portable independent check of the paired daily GPU intervals for EXP-129.

Pass the same anonymous matrix and its precommitted digest. Each method shares
the day selections across all six comparisons. The CPU uses a separate seed
and counts explicit daily indices instead of summing blocks on the device.
"""
import math

import numpy as np

import preview_blocks as job


def _counts(starts, days, span):
    n = len(starts)
    selected = (starts[:, :, None] + np.arange(span)) % days
    selected = selected.reshape(n, -1)[:, :days]
    return np.bincount(
        (selected + np.arange(n)[:, None] * days).ravel(), minlength=n * days
    ).reshape(n, days)


def interval(rows, digest, *, draws=job.DRAWS, seed=job.SEED + 1, batch_size=512):
    job.validate(rows, digest)
    if type(draws) is not int or draws < 2 or type(batch_size) is not int or not 1 <= batch_size <= 4096:
        raise ValueError("invalid bootstrap size")
    rng = np.random.default_rng(seed)
    days = len(rows)
    data = np.asarray(rows, dtype=np.float64)
    point = job.reference(rows, range(days))
    out = dict(digest=digest, seed=seed, draws=draws, point=point, intervals={})
    for span in (1, 8):
        stats = np.empty((draws, 6), dtype=np.float64)
        for start in range(0, draws, batch_size):
            size = min(batch_size, draws - start)
            starts = rng.integers(days, size=(size, math.ceil(days / span)))
            with np.errstate(over="raise", invalid="raise"):
                totals = (_counts(starts, days, span) @ data).reshape(size, 6, 3)
                if not np.isfinite(totals).all():
                    raise ValueError("nonfinite return totals")
                n, first, second = np.moveaxis(totals, 2, 0)
                stats[start:start+size] = np.divide(
                    first - second, n, out=np.full_like(n, np.nan), where=n > 0
                )
        arms = []
        for column in stats.T:
            sample = column[np.isfinite(column)]
            q = np.quantile(sample, job.LEVELS).tolist() if len(sample) else None
            if q is not None and not all(map(math.isfinite, q)):
                raise ValueError("nonfinite quantile")
            arms.append(dict(quantiles=q, empty=draws-len(sample)))
        out["intervals"][str(span)] = arms
    return out


def discrepancy(cpu, gpu):
    """Compare complete runs on the same sealed input. No sign-based pass rule."""
    for key in ("digest", "draws"):
        if cpu[key] != gpu[key]:
            raise ValueError("different input or replicate count")
    if cpu["seed"] == gpu["seed"]:
        raise ValueError("use independently seeded estimates")
    if len(cpu["point"]) != 6 or len(gpu["point"]) != 6 or not np.allclose(
        cpu["point"], gpu["point"], rtol=1e-12, atol=1e-12
    ):
        raise ValueError("point estimate mismatch")
    deltas = {}
    for block in ("1", "8"):
        arrays = []
        for result in (cpu, gpu):
            arms = result["intervals"][block]
            if len(arms) != 6 or any(a["empty"] != 0 for a in arms):
                raise ValueError("missing comparisons or empty resamples")
            a = np.asarray([arm["quantiles"] for arm in arms], dtype=float)
            if a.shape != (6, len(job.LEVELS)) or not np.isfinite(a).all() or (np.diff(a) < 0).any():
                raise ValueError("malformed quantiles")
            arrays.append(a)
        deltas[block] = float(np.max(np.abs(arrays[0] - arrays[1])))
    return deltas
