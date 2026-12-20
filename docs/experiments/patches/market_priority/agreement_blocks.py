"""Matched strata bootstrap for EXP-20261220-87 and EXP-20261220-89. Anonymous daily counters only."""
import hashlib
import json
import math

DAYS = 86
SIZES = {'A': 30, 'B': 47, 'C': 287}
SAMPLES = 131072
SEED = 122087


COUNTS_SHA256 = '4e1afb82d6609cddc6e763d975671fe4cb341c081502ad3a5b6c1f2a7deb8ff5'


GAP_SHA256 = 'b18a5c97d1490d01dd815f214fe57710d8f241b063b95cd40ed61284b78770a7'
GAP_TOTALS = {'10': (347, 214, 142, 2075, 913, 522), '4': (1247, 656, 397, 1175, 471, 267),
              '15': (80, 56, 36, 2342, 1071, 628)}


def fingerprint(counts):
    raw = json.dumps(counts, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode('ascii')).hexdigest()


def checked(counts, *, gaps=False):
    sizes = dict.fromkeys(GAP_TOTALS, 47) if gaps else SIZES
    if type(counts) is not dict or counts.keys() != sizes.keys():
        raise ValueError('wrong contrast list')
    prior = None
    for key, size in sizes.items():
        series = counts[key]
        if type(series) is not list or len(series) != DAYS:
            raise ValueError('wrong day count')
        used = set()
        daily = []
        for day in series:
            if type(day) is not list or not 1 <= len(day) <= size:
                raise ValueError('invalid stratum count')
            seen = set()
            for row in day:
                if type(row) is not list or len(row) != 7 or any(type(x) is not int for x in row):
                    raise ValueError('non-count')
                i, a, t, w, d, v, u = row
                if (i in seen or not 0 <= i < size or not 0 <= w <= t <= a
                        or not 0 <= u <= v <= d or not 1 <= a + d <= 200):
                    raise ValueError('invalid stratum')
                seen.add(i)
            used.update(seen)
            daily.append(tuple(sum(col) for col in list(zip(*day))[1:]))
        totals = tuple(map(sum, zip(*daily)))
        if gaps:
            if totals != GAP_TOTALS[key]:
                raise ValueError('unexpected gap totals')
            daily = [(a + d, t + v, w + u) for a, t, w, d, v, u in daily]
        if len(used) != size or (prior is not None and daily != prior):
            raise ValueError('inconsistent partition')
        a, t, w, d, v, u = totals
        if not gaps and (a, t, d, v, w + u) != (1250, 751, 1172, 376, 664):
            raise ValueError('unexpected population')
        prior = daily
    if fingerprint(counts) != (GAP_SHA256 if gaps else COUNTS_SHA256):
        raise ValueError('changed daily counters or stratum assignment')
    return counts


def cubes(counts, *, device, gaps=False):
    import torch
    result = []
    for key, size in (dict.fromkeys(GAP_TOTALS, 47) if gaps else SIZES).items():
        data = torch.zeros((DAYS, size, 6), dtype=torch.float64)
        for i, rows in enumerate(counts[key]):
            for idx, *values in rows:
                data[i, idx] = torch.tensor(values, dtype=torch.float64)
        # An absent side cannot appear on resampling. Include all other cells.
        totals = data.sum(0)
        keep = (totals[:, 0] > 0) & (totals[:, 3] > 0)
        result.append(data[:, keep].reshape(DAYS, -1).to(device))
    return result


def estimate(weights, cube):
    import torch
    cells = (weights @ cube).reshape(len(weights), -1, 6)
    a, b = cells[..., 0], cells[..., 3]
    common = torch.minimum(a, b)
    rates = (cells[..., 1:3] / a.clamp_min(1)[..., None] -
             cells[..., 4:6] / b.clamp_min(1)[..., None])
    return (rates * common[..., None]).sum(1) / common.sum(1, keepdim=True)


def draw(matrices, *, device, block, samples=SAMPLES, chunk=2048, seed=SEED):
    import torch
    rng = torch.Generator(device=device).manual_seed(seed + block)
    samples_out = []
    for start in range(0, samples, chunk):
        n = min(chunk, samples - start)
        bases = torch.randint(DAYS, (n, math.ceil(DAYS / block)), generator=rng, device=device)
        days = (bases[..., None] + torch.arange(block, device=device)).reshape(n, -1)[:, :DAYS] % DAYS
        w = torch.zeros((n, DAYS), device=device, dtype=torch.float64)
        w.scatter_add_(1, days, torch.ones_like(w))
        samples_out.append(torch.cat([estimate(w, x) for x in matrices], dim=1))
    values = torch.cat(samples_out)
    if torch.isinf(values).any():
        raise ValueError('invalid bootstrap estimates')
    missing = torch.isnan(values).sum(dim=0).cpu().tolist()
    if any(missing):
        return {'block': block, 'samples': samples, 'empty_support': missing, 'limits': None}
    qs = torch.tensor([.025, .975, .025 / 6, 1 - .025 / 6], dtype=torch.float64, device=device)
    return {'block': block, 'samples': samples,
            'empty_support': missing, 'limits': torch.quantile(values, qs, dim=0).cpu().tolist()}


def report(counts, *, gaps=False):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError('GPU required for the remote job')
    matrices = cubes(checked(counts, gaps=gaps), device='cuda', gaps=gaps)
    base = torch.ones((1, DAYS), dtype=torch.float64, device='cuda')
    return {'study': 'au-gaps-89' if gaps else 'au-agreement-87', 'research_only': True,
            'gpu': torch.cuda.get_device_name(),
            'estimates': torch.cat([estimate(base, x) for x in matrices], dim=1)[0].cpu().tolist(),
            'blocks': [draw(matrices, device='cuda', block=b, seed=122089 if gaps else SEED) for b in (1, 7)]}
