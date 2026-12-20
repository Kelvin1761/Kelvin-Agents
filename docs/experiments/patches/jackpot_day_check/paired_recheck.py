"""Paired day aggregates only. No file, model or host access."""
from collections import Counter
import json


def validate(rows):
    if type(rows) is not dict or rows.keys() != {"tt", "dt"}:
        raise ValueError("unknown inputs")
    expected = {"tt": [175, 2, 0, 0, 173], "dt": [782, 19, 26, 25, 712]}
    for label, days in rows.items():
        if type(days) is not list or len(days) != 352:
            raise ValueError("expected 352 paired days")
        for day in days:
            if (type(day) is not list or len(day) != 5
                    or any(type(n) is not int or not 0 <= n <= 15 for n in day)
                    or sum(day[1:]) != day[0] or (label == "tt" and day[0] > 1)):
                raise ValueError("non-count or invalid partition")
        if [sum(col) for col in zip(*days)] != expected[label]:
            raise ValueError("unexpected development cohort")


def exact_swaps(days):
    sums = Counter({0: 1})
    actual = 0
    informative = 0
    for _, a, b, _, _ in days:
        step = a - b
        if not step:
            continue
        informative += 1
        actual += step
        new = Counter()
        for s, n in sums.items():
            new[s + step] += n
            new[s - step] += n
        sums = new
    tail = sum(n for s, n in sums.items() if abs(s) >= abs(actual))
    return {"delta": actual, "nonzero_days": informative, "two_sided": tail / 2**informative}


def bootstrap(rows, *, draws=1048576, device="cuda"):
    import torch
    validate(rows)
    seed = 2026122032
    gen = torch.Generator(device=device).manual_seed(seed)
    n = len(rows["tt"])
    x = torch.tensor([rows["tt"], rows["dt"]], device=device, dtype=torch.float64).transpose(0, 1)
    x = torch.stack((x[:, :, 0], x[:, :, 1]-x[:, :, 2], x[:, :, 1]+x[:, :, 2]), dim=2)
    x = x.reshape(n, 6)
    out = {"draws": draws, "seed": seed, "device": str(device),
           "swaps": {key: exact_swaps(value) for key, value in rows.items()}}
    quantiles = torch.tensor([.025, .5, .975], dtype=x.dtype, device=device)
    for size in (1, 4, 8):
        blocks = sum(torch.roll(x, -offset, dims=0) for offset in range(size))
        result = []
        for start in range(0, draws, 4096):
            b = min(4096, draws-start)
            index = torch.randint(n, (b, n//size), device=device, generator=gen)
            result.append(blocks[index].sum(1).reshape(b, 2, 3))
        totals = torch.cat(result)
        tab = out[str(size)] = {}
        for key, t in zip(("tt", "dt"), totals.unbind(1)):
            table = t[t[:, 0] > 0]
            diff = table[:, 1] / table[:, 0]
            tab[key] = {"no_groups": draws-len(table),
                        "zero_discordant_fraction": (table[:, 2] == 0).double().mean().item(),
                        "quantiles": torch.quantile(diff, quantiles).tolist()}
    return out


if __name__ == "__main__":
    payload = None
    if payload is None:
        raise SystemExit("missing approved day aggregates")
    print("WC_PAIRED " + json.dumps(bootstrap(payload), allow_nan=False), flush=True)
