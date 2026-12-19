"""Block uncertainty for paired daily Brier totals. No individual data."""
import hashlib
import json
import math
import numpy as np

DAYS, COMPARISONS, SEED, REPS = 14, 16, 122117, 262144
DIGEST = 'a090fbe0554a3ce2e1a6cfff33994e96771a51e4604bb6ef4e7740dc7265f935'
POSITION = '29237ac30f64db91091d893ca5ba2954d44305e5778624f3ccc79fb66795b84a'
LEVELS = [.025/COMPARISONS, .025, .975, 1-.025/COMPARISONS]


def verify(rows, *, digest=DIGEST):
    if digest not in (DIGEST, POSITION):
        raise ValueError("unknown study")
    if type(rows) is not list or len(rows) != DAYS:
        raise ValueError("days")
    for day in rows:
        if type(day) is not list or len(day) != 3*COMPARISONS:
            raise ValueError("columns")
        for j in range(0, len(day), 3):
            n = day[j]
            if (type(n) is not int or not 7 <= n <= 500
                    or not all(type(d) is float and 0 < d < n for d in day[j+1:j+3])):
                raise ValueError("aggregate")
    expected = [614]*8+[604]*4+[502]*4 if digest == DIGEST else [548]*16
    if [sum(x[j] for x in rows) for j in range(0, 48, 3)] != expected:
        raise ValueError("sample size")
    if hashlib.sha256(json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()).hexdigest() != digest:
        raise ValueError("wrong release")
    return np.asarray(rows, dtype=np.float64)


def local(rows, *, digest=DIGEST):
    daily = verify(rows, digest=digest).reshape(DAYS, COMPARISONS, 3)
    def effect(total):
        return (total[..., 2]-total[..., 1])/total[..., 0]
    result = {"point": effect(daily.sum(0)).tolist()}
    for block in (1, 3):
        rng = np.random.default_rng(SEED+block)
        parts = []
        for _ in range(REPS//1024):
            s = rng.integers(0, DAYS, (1024, math.ceil(DAYS/block)))
            idx = ((s[:, :, None]+np.arange(block)) % DAYS).reshape(1024, -1)[:, :DAYS]
            parts.append(effect(daily[idx].sum(1)))
        result[str(block)] = np.quantile(np.vstack(parts), LEVELS, axis=0).tolist()
    return result


def accelerated(rows, *, digest=DIGEST):
    import torch
    x = torch.tensor(verify(rows, digest=digest), dtype=torch.float64, device='cuda').reshape(DAYS, COMPARISONS, 3)
    n, b, a = x.unbind(2)
    q = torch.tensor(LEVELS, dtype=torch.float64, device='cuda')
    out = dict(study='brier-117' if digest == DIGEST else 'brier-120', digest=digest, gpu=torch.cuda.get_device_name(0), levels=LEVELS,
               reps=REPS, seed=SEED, point=((a-b).sum(0)/n.sum(0)).tolist())
    for size in (1, 3, 0):
        # size 0 enumerates all 14**5 starts of 3-day blocks, truncating day 15.
        block = size or 3
        num = math.ceil(DAYS/block)
        draws = REPS if size else DAYS**num
        rng = torch.Generator(device='cuda').manual_seed(SEED+block)
        values = []
        for start in range(0, draws, 16384):
            count = min(16384, draws-start)
            if size:
                s = torch.randint(DAYS, (count, num), generator=rng, device='cuda')
            else:
                seq = torch.arange(start, start+count, device='cuda')
                s = torch.stack([(seq // DAYS**i) % DAYS for i in range(num)], dim=-1)
            idx = ((s[:, :, None]+torch.arange(block, device='cuda')) % DAYS).flatten(1)[:, :DAYS]
            w = torch.zeros_like(idx)
            w.scatter_add_(1, idx, torch.ones_like(idx))
            weights = w.double()
            values.append((weights @ (a-b))/(weights @ n))
        z = torch.cat(values)
        if z.shape != (draws, COMPARISONS) or not torch.isfinite(z).all():
            raise ValueError('shape')
        out[str(size)] = {"bounds": torch.quantile(z, q, dim=0).tolist(), "n": draws}
    return out


if __name__ == '__main__':
    anonymous = None
    print("WC_C117 " + json.dumps(accelerated(anonymous), allow_nan=False))
