"""EXP-20261220-04. Resample seven paired AU development contrasts and count only."""
from __future__ import annotations

import json
import math

SEED = 122004
NDAYS, NRACES, NTESTS = 86, 2422, 7


def daily_totals(rows):
    """Enforce the approved anonymous payload schema before packaging and on the worker."""
    if type(rows) is not list or len(rows) != NDAYS:
        raise ValueError("unexpected number of days")
    normalized = []
    for row in rows:
        if (type(row) is not list or len(row) != NTESTS+1
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in row)):
            raise ValueError("only numeric totals allowed")
        n = row[-1]
        if n != int(n) or not 1 <= n <= 250:
            raise ValueError("bad race count")
        if any(abs(v) > 20*n for v in row[:5]) or any(int(v) != v or abs(v) > n for v in row[5:7]):
            raise ValueError("out-of-range contrast")
        # The difference between two references must agree for both variants.
        if abs((row[0]-row[1]) - (row[2]-row[3])) > 1e-8:
            raise ValueError("unpaired contrasts")
        normalized.append([round(v, 11) for v in row[:5]] + [int(v) for v in row[5:]])
    if sum(row[-1] for row in normalized) != NRACES:
        raise ValueError("changed denominator")
    return normalized


def resample(rows, iterations=524288):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("GPU not attached")
    device = "cuda"
    x = torch.tensor(daily_totals(rows), dtype=torch.float64, device=device)
    rng = torch.Generator(device=device).manual_seed(SEED)
    levels = [.025/NTESTS, .025, .5, .975, 1-.025/NTESTS]
    q = torch.tensor(levels, device=device, dtype=x.dtype)
    out = {"seed": SEED, "draws": iterations, "levels": levels, "days": NDAYS,
           "races": NRACES, "point": (x[:, :-1].sum(0) / x[:, -1].sum()).tolist()}
    for size in (1, 7):
        samples = []
        for start in range(0, iterations, 4096):
            # Take the same days for all seven contrasts, never sampling individual horses.
            j = torch.randint(NDAYS, (min(iterations-start, 4096), math.ceil(NDAYS/size), 1),
                              generator=rng, device=device)
            idx = ((j + torch.arange(size, device=device)) % NDAYS).flatten(1)[:, :NDAYS]
            sums = x[idx].sum(dim=1)
            samples.append(sums[:, :-1] / sums[:, -1:])
        estimates = torch.cat(samples)
        assert estimates.shape == (iterations, NTESTS) and torch.isfinite(estimates).all()
        quantiles = torch.quantile(estimates, q, dim=0)
        out[str(size)] = {"quantiles": quantiles.tolist(),
                          "quarter_deviation": torch.stack([
                              (torch.quantile(part, q, dim=0) - quantiles).abs().amax(0)
                              for part in estimates.chunk(4)]).amax(0).tolist()}
    return out


if __name__ == "__main__":
    payload = None
    if payload is None:
        raise SystemExit("validated daily aggregates required")
    print("WC_ORDER_STUDY " + json.dumps(resample(payload), allow_nan=False))
