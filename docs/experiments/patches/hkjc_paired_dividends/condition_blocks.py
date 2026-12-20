"""Standalone anonymous paired calendar-block bootstrap; no project imports."""
import hashlib
import json
import math

SEED = 20261220129
DRAWS = 524288


def validate(rows, digest, *, unit='race'):
    if unit not in ('race', 'runner'):
        raise ValueError('invalid opportunity unit')
    bound = 12 if unit == 'race' else 12 * 14
    if type(rows) is not list or not 15 <= len(rows) <= 400:
        raise ValueError('expected 15–400 daily rows')
    if type(digest) is not str or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise ValueError('invalid SHA-256 digest')
    try:
        raw = json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('invalid JSON') from exc
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('digest mismatch')
    if type(rows[0]) is not list or len(rows[0]) not in (3, 6, 18):
        raise ValueError('expected one, two or six triples')
    width = len(rows[0])
    totals = [0] * (width // 3)
    empty_days = [0] * len(totals)
    for row in rows:
        if type(row) is not list or len(row) != width:
            raise ValueError('inconsistent row width')
        for k in range(len(totals)):
            n, a, b = row[3*k:3*k+3]
            if type(n) is not int or not 0 <= n <= bound:
                raise ValueError('invalid opportunity count')
            for value in (a, b):
                try:
                    valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
                except OverflowError:
                    valid = False
                if not valid:
                    raise ValueError('invalid return')
            if n == 0 and (a != 0 or b != 0):
                raise ValueError('return without opportunity')
            totals[k] += n
            empty_days[k] += n == 0
    if not all(totals):
        raise ValueError('empty comparison')
    return {'totals': totals, 'empty_days': empty_days}


def reference(rows, indices):
    """Exact direct estimate for explicitly supplied circular-bootstrap day indices."""
    indices = tuple(indices)
    if any(type(i) is not int or not 0 <= i < len(rows) for i in indices):
        raise ValueError('invalid index')
    output = []
    for k in range(len(rows[0]) // 3):
        n = sum(rows[i][3*k] for i in indices)
        output.append(math.fsum(rows[i][3*k+1] / n - rows[i][3*k+2] / n for i in indices) if n else None)
    return output


def interval(rows, digest, *, device='cuda', draws=DRAWS, seed=SEED, batch_size=512, unit='race'):
    """Paired percentile intervals; circular blocks of 1 and 8, truncated to N days."""
    evidence = validate(rows, digest, unit=unit)
    if type(draws) is not int or draws < 2 or type(batch_size) is not int or not 1 <= batch_size <= 4096:
        raise ValueError('invalid draw or batch count')
    import torch
    days = len(rows)
    comparisons = len(rows[0]) // 3
    scales = [max(1.0, *(float(row[3*k+j]) for row in rows for j in (1, 2))) for k in range(comparisons)]
    data = torch.tensor([[[row[3*k], row[3*k+1] / scales[k], row[3*k+2] / scales[k]]
                          for k in range(comparisons)] for row in rows], dtype=torch.float64, device=device)
    sums = data.sum(0)
    point = (((sums[:, 1] - sums[:, 2]) / sums[:, 0]) * torch.tensor(scales, device=device, dtype=torch.float64)).tolist()
    if not all(math.isfinite(p) for p in point):
        raise ValueError('point outside float range')
    gen = torch.Generator(device=device).manual_seed(seed)
    alpha = 0.025 / comparisons
    levels = torch.tensor((alpha, .025, .5, .975, 1-alpha), dtype=torch.float64, device=device)
    output = {'digest': digest, 'unit': unit, 'seed': seed, 'draws': draws, 'point': point,
              'empty_days': evidence['empty_days'], 'intervals': {}}
    for size in (1, 8):
        full, rem = divmod(days, size)
        grouped = sum(data.roll(-offset, 0) for offset in range(size))
        remainder = sum((data.roll(-offset, 0) for offset in range(rem)), torch.zeros_like(data)) if rem else None
        batches = []
        for start in range(0, draws, batch_size):
            batch = min(batch_size, draws - start)
            starts = torch.randint(days, (batch, full + bool(rem)), generator=gen, device=device)
            selected = grouped[starts[:, :full]].sum(1)
            if rem:
                selected = selected + remainder[starts[:, full]]
            batches.append((selected[:, :, 1] - selected[:, :, 2]) / selected[:, :, 0])
        result = []
        for k, sample in enumerate(torch.cat(batches).unbind(1)):
            good = sample[torch.isfinite(sample)]
            quantiles = (torch.quantile(good, levels) * scales[k]).tolist() if len(good) else None
            if quantiles is not None and not all(math.isfinite(q) for q in quantiles):
                raise ValueError('interval outside float range')
            result.append({'empty': draws - len(good), 'quantiles': quantiles})
        output['intervals'][str(size)] = result
    return output
