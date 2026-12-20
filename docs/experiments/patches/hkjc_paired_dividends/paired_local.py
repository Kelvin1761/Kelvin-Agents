"""Independent NumPy calculation with explicitly expanded block indices."""

import numpy as np
import argparse, json
from pathlib import Path
from paired_intervals import validate


def run(matrix, draws=32768):
    validate(matrix)
    x = np.array(matrix, dtype=float).reshape(352, 8, 3)

    def delta(rows):
        count = rows[..., 0]
        return (rows[..., 1] - rows[..., 2]) / np.where(count > 0, count, np.nan)

    total = x.sum(axis=0)
    loo = delta(total - x)
    summary = {
        "total": total.tolist(),
        "delta": delta(total).tolist(),
        "leave_one_out": np.stack([np.nanmin(loo, axis=0), np.nanmax(loo, axis=0)], axis=1).tolist(),
        "first": delta(x[:176].sum(axis=0)).tolist(),
        "last": delta(x[176:].sum(axis=0)).tolist(),
    }
    rng = np.random.default_rng(2026122045)
    for k in (1, 8):
        samples = []
        for offset in range(0, draws, 256):
            starts = rng.integers(0, len(x), size=(min(draws - offset, 256), len(x) // k))
            rows = ((starts[:, :, None] + np.arange(k)) % len(x)).reshape(len(starts), -1)
            counts = np.zeros((len(starts), len(x)), dtype=float)
            np.add.at(counts, (np.arange(len(starts))[:, None], rows), 1)
            samples.append(delta((counts @ x.reshape(352, -1)).reshape(len(starts), 8, 3)))
        combined = np.concatenate(samples)
        summary[str(k)] = {
            "q": np.nanquantile(combined, [0.003125, 0.025, 0.5, 0.975, 0.996875], axis=0).T.tolist(),
            "empty": np.isnan(combined).sum(axis=0).tolist(),
        }
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("matrix", type=Path)
    print(json.dumps(run(json.loads(p.parse_args().matrix.read_bytes())), allow_nan=False))
