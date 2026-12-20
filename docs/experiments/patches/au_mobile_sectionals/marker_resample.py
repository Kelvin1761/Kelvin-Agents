"""EXP-20261220-115. Anonymous event counts and credit sums; no individual records."""
import hashlib
import itertools
import json
import math
import numpy as np

SEED, REPS = 122115, 262144
LEVELS = [1, 16, 624, 639]
TOTALS = [380, 380, 360, 94]


def check(rows, n=13):
    if type(rows) is not list or len(rows) != n or n not in (13, 72):
        raise ValueError("cluster count")
    for row in rows:
        if type(row) is not list or len(row) != 16:
            raise ValueError("columns")
        for i in range(0, 16, 4):
            count = row[i]
            if type(count) is not int or not 0 <= count <= 256 or (n == 13 and 0 < count < 3):
                raise ValueError("cluster size")
            if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= count
                   for v in row[i+1:i+4]):
                raise ValueError("sum")
    if [sum(row[j] for row in rows) for j in range(0, 16, 4)] != TOTALS:
        raise ValueError("coverage")
    return hashlib.sha256(json.dumps(rows, separators=(',', ':'), allow_nan=False).encode('ascii')).hexdigest()


def exact_multiplicities(n):
    """Stars and bars, each allocation replicated by its multinomial probability mass."""
    if type(n) is not int or not 2 <= n <= 13:
        raise ValueError("enumeration size")
    slots = 2*n-1
    count = math.comb(slots, n-1)
    cuts = np.empty((count, n+1), dtype=np.int8)
    cuts[:, 0], cuts[:, n] = -1, slots
    values = itertools.chain.from_iterable(itertools.combinations(range(slots), n-1))
    cuts[:, 1:n] = np.fromiter(values, dtype=np.int8, count=count*(n-1)).reshape(count, n-1)
    weights = np.diff(cuts, axis=1)-1
    factorial = np.array([math.factorial(i) for i in range(n+1)], dtype=np.int64)
    mass = np.full(count, factorial[n], dtype=np.int64)
    for j in range(n):
        mass //= factorial[weights[:, j]]
    if (weights.min() != 0 or weights.max() != n or not np.all(weights.sum(1) == n)
            or mass.sum() != n**n or mass.min() != 1):
        raise ValueError("bad enumeration")
    return weights, mass


def reference(rows):
    n = len(rows)
    digest = check(rows, n)
    table = np.asarray(rows, dtype=np.float64)
    rng = np.random.default_rng(SEED+n)
    def value(nums):
        t = nums.reshape(-1, 4, 4)
        rate = t[..., 1:]/np.where(t[..., :1] > 0, t[..., :1], np.nan)
        return np.concatenate([rate, rate[..., 1:2]-rate[..., 2:3]], axis=2).reshape(-1, 16)
    draws = []
    for _ in range(REPS//2048):
        weights = rng.multinomial(n, np.ones(n)/n, size=2048)
        draws.append(value(weights @ table))
    x = np.concatenate(draws)
    if x.shape != (REPS, 16):
        raise ValueError("size")
    return dict(digest=digest, point=value(table.sum(0))[0].tolist(),
                missing=np.isnan(x).sum(0).tolist(),
                bounds=np.nanquantile(x, np.asarray(LEVELS)/640, axis=0).tolist())


def accelerated(rows):
    import torch
    digest = check(rows)
    device = torch.device('cuda')
    matrix = torch.tensor(rows, dtype=torch.float64, device=device)
    n = len(rows)
    levels = torch.tensor(LEVELS, dtype=torch.int64, device=device)
    def stats(weights, mass):
        sums = (weights @ matrix).reshape(-1, 4, 4)
        summary, missing = [], []
        for j in range(4):
            valid = sums[:, j, 0] > 0
            m = mass[valid]
            total = m.sum()
            missing.append(int(mass.sum() - total))
            if total <= 0:
                raise ValueError("missing comparisons")
            q = sums[:, j][valid]
            rates = q[:, 1:]/q[:, 0:1]
            values = torch.cat((rates, rates[:, 1:2]-rates[:, 2:3]), dim=1)
            for c in range(4):
                v, order = values[:, c].sort()
                acc = m[order].cumsum(0)
                # Exact integer quantile thresholds; no floating mass rounded away.
                rank = torch.div(total*levels + 639, 640, rounding_mode='floor')
                summary.append(v[torch.searchsorted(acc, rank)].tolist())
        return dict(bounds=np.asarray(summary).T.tolist(), missing=missing)
    original = matrix.sum(0).reshape(4, 4)
    rates = original[:, 1:]/original[:, :1]
    p = torch.cat((rates, rates[:, 1:2]-rates[:, 2:3]), dim=1).flatten()
    rng = torch.Generator(device=device).manual_seed(SEED+n)
    ids = torch.randint(n, (REPS, n), generator=rng, device=device)
    counts = torch.zeros_like(ids)
    counts.scatter_add_(1, ids, torch.ones_like(ids))
    random = stats(counts.double(), torch.ones(REPS, dtype=torch.int64, device=device))
    w, m = exact_multiplicities(n)
    exact = stats(torch.tensor(w, device=device, dtype=torch.float64),
                  torch.tensor(m, device=device, dtype=torch.int64))
    return dict(study="marker-115", digest=digest, gpu=torch.cuda.get_device_name(0), levels=LEVELS,
                point=p.tolist(), random=random, exact=exact, vectors=len(w), mass=int(m.sum()),
                seed=SEED+n, reps=REPS)


if __name__ == '__main__':
    anonymous = None
    print('WC_C115 ' + json.dumps(accelerated(anonymous), allow_nan=False))
