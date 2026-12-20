"""EXP-20261220-07. Only numeric day-level paired sums cross the boundary."""
from __future__ import annotations

import json
import math


def numeric_payload(doc):
    if (doc["protocol"] != "EXP-20261220-07" or doc["descriptive_only"] is not True
            or doc["groups"] != ["win", "place2", "place3"] or doc["warmup"] != 20
            or doc["test_days"] != {"au": 90, "hkjc": 332}[doc["platform"]]
            or len(doc["day_totals"]) != doc["test_days"]):
        raise ValueError("unexpected population")
    required = ["n", "p", "y", "sq", "ref_sq", "ll", "ref_ll", "leaders", "lead_p",
                "lead_y", "races", "winner_nll", "ref_winner_nll"]
    if doc["columns"] != required:
        raise ValueError("unknown schema")
    output = []
    for day in doc["day_totals"]:
        if len(day) != 3:
            raise ValueError("unknown market count")
        row = []
        for market, values in enumerate(day, 1):
            if len(values) != len(required) or not all(
                type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 100000 for v in values
            ):
                raise ValueError("invalid numeric day")
            n, p, y, b, rb, ll, rll, leaders, lp, ly, races, w, rw = values
            if not (all(int(x) == x for x in (n, y, leaders, ly, races))
                    and n <= 5000 and y == races * market and abs(p - y) < 1e-6
                    and b <= n and rb <= n and ll <= 36*n and rll <= 36*n
                    and ly <= leaders <= races <= n and lp <= leaders
                    and w <= 36*races and rw <= 36*races and (market == 1 or w == rw == 0)):
                raise ValueError("incoherent day")
            row.append([int(n), b-rb, ll-rll, int(leaders), lp-ly, int(races), w-rw])
        if not row[0][0] or row[1][0] + row[2][0] > row[0][0]:
            raise ValueError("missing or inconsistent day")
        output.append(row)
    return output


def intervals(samples, iterations=524288, device="cuda"):
    """Nominal descriptive intervals, not promotion tests. No silent zero-fill."""
    import torch

    x = torch.tensor(samples, dtype=torch.float64, device=device)
    n = len(x)
    if x.shape != (n, 3, 7) or n < 7 or not torch.isfinite(x).all():
        raise ValueError("invalid totals")
    seed = 122007 + n
    rng = torch.Generator(device=device).manual_seed(seed)
    report = {"seed": seed, "days": n, "draws": iterations, "device": str(device)}
    for size in (1, 7):
        boot = []
        for start in range(0, iterations, 2048):
            batch = min(iterations-start, 2048)
            positions = torch.randint(n, (batch, math.ceil(n/size), 1), device=device, generator=rng)
            idx = ((positions + torch.arange(size, device=device)) % n).flatten(1)[:, :n]
            sums = x[idx].sum(1)
            # Paired differences. Positive leader error means overestimation.
            pieces = [sums[:, :, 1] / sums[:, :, 0], sums[:, :, 2] / sums[:, :, 0],
                      sums[:, :, 4] / sums[:, :, 3], sums[:, :1, 6] / sums[:, :1, 5]]
            boot.append(torch.cat(pieces, dim=1))
        distribution = torch.cat(boot)
        labels = [g + "_" + metric for metric in ("brier", "nll", "leader_error")
                  for g in ("win", "place2", "place3")] + ["win_multiclass_nll"]
        interval = {}
        q = torch.tensor([.025, .5, .975], dtype=x.dtype, device=device)
        for label, column in zip(labels, distribution.unbind(dim=1)):
            valid = column[torch.isfinite(column)]
            interval[label] = {"missing": iterations - len(valid),
                               "quantiles": torch.quantile(valid, q).tolist() if len(valid) else None}
        report[str(size)] = interval
    return report


if __name__ == "__main__":
    data = None  # Populate with verified anonymous numeric arrays only.
    if data is None:
        raise SystemExit("missing approved totals")
    for table in data:
        print("WC_CALIBRATION " + json.dumps(intervals(table), allow_nan=False), flush=True)
