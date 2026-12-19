"""EXP-20261220-21. Numeric sufficient statistics only; no model or file access."""
import json
import math

METRICS = ("first", "middle", "last", "first_middle", "first_last", "middle_last")


def validate(rows):
    if type(rows) is not list or len(rows) != 18:
        raise ValueError("unexpected day count")
    for row in rows:
        if (type(row) is not list or len(row) != 16 or type(row[0]) is not int or not 1 <= row[0] <= 105
                or not all(type(v) in (int, float) and math.isfinite(v) and abs(v) <= row[0] for v in row[1:])):
            raise ValueError("unexpected daily values")
        for col in (1, 6, 11):
            x, y, xx, yy, xy = row[col:col + 5]
            if (min(xx, yy) < 0 or xx * row[0] < x*x - 1e-12 or yy * row[0] < y*y - 1e-12
                    or xx * yy < xy*xy - 1e-12):
                raise ValueError("invalid moments")
    if sum(x[0] for x in rows) != 105:
        raise ValueError("unexpected pair count")


def intervals(rows, *, draws=524288, device="cuda"):
    import torch
    validate(rows)
    x = torch.tensor(rows, device=device, dtype=torch.float64)
    seed = 122021
    gen = torch.Generator(device=device).manual_seed(seed)
    report = {"draws": draws, "seed": seed, "days": len(rows), "device": str(device)}
    quantiles = torch.tensor([.025, .5, .975], dtype=x.dtype, device=device)
    for length in (1, 3):
        runs = []
        step = torch.arange(length, device=device)
        for first in range(0, draws, 8192):
            batch = min(draws-first, 8192)
            index = torch.randint(len(rows), (batch, len(rows)//length, 1), device=device, generator=gen)
            sums = x[(index + step) % len(rows)].sum((1, 2))
            n = sums[:, :1]
            sx, sy, xx, yy, xy = sums[:, 1:].reshape(batch, 3, 5).unbind(-1)
            dx, dy = xx - sx*sx/n, yy - sy*sy/n
            corr = torch.where((dx > 1e-14) & (dy > 1e-14),
                               (xy - sx*sy/n) / torch.sqrt(dx*dy), float("nan"))
            a, b, c = corr.unbind(-1)
            runs.append(torch.stack([a, b, c, a-b, a-c, b-c], dim=1))
        table = {}
        for label, sample in zip(METRICS, torch.cat(runs).unbind(1)):
            valid = sample[torch.isfinite(sample)]
            table[label] = {"missing": draws - len(valid),
                            "quantiles": torch.quantile(valid, quantiles).tolist() if len(valid) else None}
        report[str(length)] = table
    return report


if __name__ == "__main__":
    payload = None
    if payload is None:
        raise SystemExit("no approved inputs")
    print("WC_REPEAT " + json.dumps(intervals(payload), allow_nan=False), flush=True)
