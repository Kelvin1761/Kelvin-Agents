"""EXP-20261219-13. Paired resampling of day totals, never runner records."""
from __future__ import annotations

import json
import math


def daily_totals(days):
    if len(days) != 96:
        raise ValueError("unexpected test population")
    out = []
    for day in days:
        row = []
        for population in (0, 1):
            n = day["n"][population]
            losses = day["metrics"][population][0]
            if type(n) is not int or not 0 <= n <= 250 or len(losses) != 4:
                raise ValueError("invalid day")
            if not all(type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 20*n for x in losses):
                raise ValueError("invalid loss")
            row.extend((n, losses[1]-losses[0], losses[2]-losses[1], losses[3]-losses[1]))
        if row[4] > row[0]:
            raise ValueError("inconsistent cohorts")
        out.append(row)
    return out


def resample(data, iterations=262144, device="cuda"):
    import torch
    x = torch.tensor(data, device=device, dtype=torch.float64).reshape(96, 2, 4)
    if not torch.isfinite(x).all() or (x[:, :, 0] < 0).any() or (x[:, :, 0].sum(0) <= 0).any():
        raise ValueError("bad data")
    rng = torch.Generator(device=device).manual_seed(121913)
    out = {"seed": 121913, "draws": iterations,
           "order": ["place_minus_base", "within_minus_place", "context_minus_place"]}
    for size in (1, 7):
        samples = []
        for i in range(0, iterations, 4096):
            # Circular moving blocks. Crop the last block to exactly 96 days.
            j = torch.randint(96, (min(4096, iterations-i), math.ceil(96/size), 1),
                              generator=rng, device=device)
            idx = ((j + torch.arange(size, device=device)) % 96).flatten(1)[:, :96]
            draws = x[idx].sum(1)
            if (draws[:, :, :1] <= 0).any():
                raise ValueError("empty draw")
            samples.append(draws[:, :, 1:]/draws[:, :, :1])
        paired = torch.cat(samples)
        q = torch.tensor([.0125, .5, .9875], device=device, dtype=x.dtype)
        quantiles = torch.quantile(paired, q, dim=0)
        out[str(size)] = {"quantiles": quantiles.tolist(),
                          "fraction_below_zero": (paired < 0).double().mean(0).tolist(),
                          "max_quarter_difference": max(
                              (torch.quantile(chunk, q, dim=0)-quantiles).abs().max().item()
                              for chunk in paired.chunk(4))}
    return out


if __name__ == "__main__":
    # Substitute only the eight numeric totals per anonymised day, after validation.
    payload = None
    if payload is None:
        raise SystemExit("missing daily aggregates")
    print("WC_PAIRED " + json.dumps(resample(payload), allow_nan=False))
