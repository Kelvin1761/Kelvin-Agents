"""Anonymous paired daily bootstrap. No project files or project imports required."""
import hashlib
import json
import math

SEED = 20261220129
DRAWS = 524288
LEVELS = (0.025 / 6, 0.025, 0.5, 0.975, 1 - 0.025 / 6)


def validate(rows, digest):
    if type(rows) is not list or not 230 <= len(rows) <= 300:
        raise ValueError('expected 230–300 daily rows')
    if type(digest) is not str or len(digest) != 64:
        raise ValueError('required SHA-256 digest')
    try:
        raw = json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('invalid JSON') from exc
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('digest mismatch')
    totals = [0] * 6
    for row in rows:
        if type(row) is not list or len(row) != 18:
            raise ValueError('expected six triples')
        for arm in range(6):
            n, a, b = row[3 * arm:3 * arm + 3]
            if type(n) is not int or not 0 <= n <= 12:
                raise ValueError('invalid opportunity count')
            if n == 0 and (a != 0 or b != 0):
                raise ValueError('return without an opportunity')
            for v in (a, b):
                try:
                    valid = type(v) in (int, float) and math.isfinite(v) and v >= 0
                except OverflowError:
                    valid = False
                if not valid:
                    raise ValueError('invalid return')
            totals[arm] += n
        for arm in (0, 2, 4):
            if row[3 * arm:3 * arm + 2] != row[3 * arm + 3:3 * arm + 5]:
                raise ValueError('paired pool mismatch')
    if not all(totals):
        raise ValueError('empty contrast')
    return totals


def reference(rows, indices):
    """Straight CPU calculation for explicitly supplied shared day indices."""
    result = []
    for arm in range(6):
        n = sum(rows[i][3 * arm] for i in indices)
        if not n:
            result.append(None)
        else:
            # Divide first to reduce the risk of overflow for extreme returns.
            result.append(math.fsum((rows[i][3 * arm + 1] / n - rows[i][3 * arm + 2] / n) for i in indices))
    return result


def interval(rows, digest, *, device='cuda', draws=DRAWS, seed=SEED, batch_size=512):
    """Paired percentile intervals in return units per opportunity, six fixed contrasts.

    Eight-day circular blocks are concatenated and the last is truncated to N days.
    Empty-denominator replicates are excluded separately and reported.
    """
    validate(rows, digest)
    if type(draws) is not int or draws < 2 or type(batch_size) is not int or not 1 <= batch_size <= 4096:
        raise ValueError('invalid draw or batch count')
    import torch
    n_days = len(rows)
    # Scaling each contrast avoids overflow in intermediate bootstrap sums.
    scales = [max(1.0, max(float(row[3*k+j]) for row in rows for j in (1, 2))) for k in range(6)]
    normalized = [[[row[3*k], row[3*k+1] / scales[k], row[3*k+2] / scales[k]]
                   for k in range(6)] for row in rows]
    data = torch.tensor(normalized, dtype=torch.float64, device=device)
    totals = data.sum(0)
    point = ((totals[:, 1] - totals[:, 2]) / totals[:, 0]).tolist()
    point = [p * s for p, s in zip(point, scales)]
    if not all(math.isfinite(p) for p in point):
        raise ValueError('point estimate outside float range')
    gen = torch.Generator(device=device).manual_seed(seed)
    levels = torch.tensor(LEVELS, dtype=torch.float64, device=device)
    output = {'digest': digest, 'seed': seed, 'draws': draws, 'point': point, 'intervals': {}}
    for size in (1, 8):
        full, rem = divmod(n_days, size)
        grouped = sum(data.roll(-offset, 0) for offset in range(size))
        remainder = sum((data.roll(-offset, 0) for offset in range(rem)), torch.zeros_like(data)) if rem else None
        batches = []
        for start in range(0, draws, batch_size):
            batch = min(batch_size, draws - start)
            starts = torch.randint(n_days, (batch, full + bool(rem)), generator=gen, device=device)
            sums = grouped[starts[:, :full]].sum(1)
            if rem:
                sums = sums + remainder[starts[:, full]]
            pairs = (sums[:, :, 1] - sums[:, :, 2]) / sums[:, :, 0]
            batches.append(pairs)
        results = []
        for arm, sample in enumerate(torch.cat(batches).unbind(1)):
            good = sample[torch.isfinite(sample)]
            q = (torch.quantile(good, levels) * scales[arm]).tolist() if len(good) else None
            if q is not None and not all(math.isfinite(v) for v in q):
                raise ValueError('interval outside float range')
            results.append({'empty': draws - len(good), 'quantiles': q})
        output['intervals'][str(size)] = results
    return output
