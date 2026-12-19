"""Independent check for EXP-20261220-07 using day counts and NumPy, without torch."""
import numpy as np


def verify(data, cloud, draws=32768):
    """Recompute the three leader errors per region and check each cloud interval.

    A source row has already passed resample.numeric_payload. Deliberately do not
    reuse the CUDA implementation or its random generator / sample size.
    """
    raw = np.asarray(data, dtype=np.float64)
    n = len(raw)
    if (n < 7 or n != cloud.get("days") or raw.shape != (n, 3, 7)
            or not np.isfinite(raw).all() or draws < 1024):
        raise ValueError("unexpected day totals")
    rng = np.random.default_rng(20261220 + n)
    report = {}
    for size in (1, 7):
        starts = np.arange(n)
        complete, tail = divmod(n, size)
        block = sum(np.roll(raw[:, :, 3:5], -i, axis=0) for i in range(size))
        if tail:
            partial = sum(np.roll(raw[:, :, 3:5], -i, axis=0) for i in range(tail))
        simulation = []
        for start in range(0, draws, 512):
            count = min(512, draws - start)
            batch = rng.choice(starts, (count, complete))
            totals = block[batch].sum(axis=1)
            if tail:
                totals += partial[rng.choice(starts, count)]
            with np.errstate(divide="ignore", invalid="ignore"):
                simulation.append(totals[:, :, 1] / totals[:, :, 0])
        ratios = np.concatenate(simulation, axis=0)
        for col, group in enumerate(("win", "place2", "place3")):
            key = group + "_leader_error"
            values = ratios[:, col]
            valid = values[np.isfinite(values)]
            if len(valid) != draws:
                raise ValueError("empty bootstrap cell")
            reference = cloud[str(size)][key]
            q = np.asarray(reference["quantiles"], dtype=np.float64)
            if q.shape != (3,) or not np.isfinite(q).all() or reference["missing"] or np.any(q[:-1] > q[1:]):
                raise ValueError("unusable reference")
            actual = np.quantile(values, [.025, .5, .975])
            report[f"{size}_{group}"] = {
                "quantiles": actual.tolist(),
                "max_abs_pp": float(100 * max(abs(actual - q))),
            }
    return report
