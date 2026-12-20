"""EXP-55: loss and concordance paired differences on daily aggregate counts.

Input has no IDs, dates or per-runner records. Each day has two label blocks.
A block contains (n, comparable pairs) then 5 triples of summed Brier, NLL,
and concordance scores. Deterministic circular blocks keep adjacent days.
"""
import json
import math

import numpy as np

LABELS = ('top2', 'top3')
ARMS = ('baseline', 'first', 'middle', 'late', 'all_three')
BLOCK = 3
DRAWS = 100_000
SEED = 2026122052
WIDTH = 2 + 3 * len(ARMS)


def check(matrix):
    if not isinstance(matrix, list) or not 1 <= len(matrix) <= 22:
        raise ValueError('wrong number of days')
    for row in matrix:
        if not isinstance(row, list) or len(row) != WIDTH * len(LABELS):
            raise ValueError('wrong daily width')
        if any(type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 100000 for v in row):
            raise ValueError('unexpected data')
        for offset in (0, WIDTH):
            n, pairs = row[offset:offset + 2]
            if type(n) is not int or type(pairs) is not int or not 1 <= n <= 800 or n != row[0]:
                raise ValueError('wrong sample sizes')
            if pairs > n * (n-1) // 2:
                raise ValueError('wrong pair count')
            for pos in range(offset+2, offset+WIDTH, 3):
                brier, _, score = row[pos:pos+3]
                if brier > n or score > pairs or int(2 * score) != 2 * score:
                    raise ValueError('invalid totals')
    return np.asarray(matrix, dtype=np.float64)


def draws(days):
    if days < 6:
        return None
    rng = np.random.default_rng(SEED)
    start = rng.integers(days, size=(DRAWS, (days + BLOCK - 1) // BLOCK))
    return ((start[..., None] + np.arange(BLOCK)) % days).reshape(DRAWS, -1)[:, :days].copy()


def sum_indices(data, indices, *, gpu=False):
    """Sum already-validated daily data at supplied draw indices."""
    if gpu:
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA unavailable')
        x = torch.as_tensor(data, device='cuda', dtype=torch.float64)
        pieces = []
        for start in range(0, len(indices), 8192):
            ii = torch.as_tensor(indices[start:start + 8192], device='cuda')
            pieces.append(x[ii].sum(dim=1).cpu().numpy())
        return np.concatenate(pieces, axis=0)
    # CPU reference independently computes daily multiplicities.
    counts = np.stack([(indices == i).sum(axis=1) for i in range(len(data))], axis=1)
    return counts @ data


def resample(matrix, *, gpu=False):
    data = check(matrix)
    indices = draws(len(data))
    if indices is None:
        return None
    return sum_indices(data, indices, gpu=gpu)


def summarize(matrix, *, gpu=False):
    data = check(matrix)
    boot = resample(matrix, gpu=gpu)
    total = data.sum(axis=0)
    leave = total - data
    result = {'days': len(data), 'draws': 0 if boot is None else len(boot), 'records': []}
    for j, label in enumerate(LABELS):
        base = WIDTH * j
        for metric, pos, denom in [('brier', 0, base), ('logloss', 1, base),
                                   ('concordance', 2, base+1)]:
            ref = base + 2 + pos
            for k, arm in enumerate(ARMS):
                idx = ref + 3 * k
                valid = data[:, denom] > 0
                better = data[:, idx] > data[:, ref] if pos == 2 else data[:, idx] < data[:, ref]
                row = {'label':label, 'metric':metric, 'arm':arm,
                       'n':int(total[denom]), 'days':int(valid.sum()),
                       'better':int((valid & better).sum())}
                result['records'].append(row)
                if not total[denom]:
                    continue
                row['mean'] = float(total[idx] / total[denom])
                if not k:
                    continue
                row['delta'] = float((total[idx] - total[ref]) / total[denom])
                def ratios(totals):
                    subset = totals[totals[:, denom] > 0]
                    return (subset[:, idx] - subset[:, ref]) / subset[:, denom]
                omitted = ratios(leave)
                if omitted.size:
                    row['leave'] = [float(omitted.min()), float(omitted.max())]
                if boot is not None:
                    sampled = ratios(boot)
                    row['valid_draws'] = len(sampled)
                    if sampled.size:
                        row['range'] = np.quantile(sampled, [0.025, 0.975]).tolist()
    return result


if __name__ == '__main__':
    matrix = None
    print('RQ55_RESULT', json.dumps(summarize(matrix, gpu=True), allow_nan=False, separators=(',',':')))
