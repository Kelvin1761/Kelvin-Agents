"""Chronological three-block paired sensitivity on the frozen EXP-04 totals.

The only data accepted by `run` are the already-defined anonymous 86x8 daily
sums; no individual runners, prices, outcomes, or production data are read.
Circular blocks wrap *within* each period; late-minus-early uses paired draws
within each period and independent draws across disjoint periods. Exploratory.
"""
from __future__ import annotations

import math
import numpy as np
try:
    daily_totals  # When appended after the original definitions in a worker.
except NameError:
    from paired_resample import daily_totals

SEED = 122070
DRAWS = 524288
CHUNK = 4096
SEGMENTS = (28, 29, 29)
# Source order from model_priority_audit.DIFFERENCES.
COLUMN_INDEX = (2, 3, 5, 6)
METRICS = ('partner_model_q', 'partner_power_q', 'partner_model_hit', 'partner_power_hit')
PERIODS = ('early', 'middle', 'late')
LEVELS = (.025 / 16, .025, .5, .975, 1 - .025 / 16)


def _project(rows):
    values = np.asarray(daily_totals(rows), dtype=np.float64)
    return np.column_stack((values[:, COLUMN_INDEX], values[:, -1]))


def _groups(values, sizes):
    if len(sizes) != 3 or any(type(x) is not int or x < 1 for x in sizes) or sum(sizes) != len(values):
        raise ValueError('invalid period sizes')
    starts = np.cumsum((0,) + tuple(sizes))
    return [values[starts[i]:starts[i+1]] for i in range(3)]


def index_blocks_numpy(rng, *, n, draws, block):
    """Sample n clustered days per draw, circular only within this period."""
    if any(type(v) is not int or v < 1 for v in (n, draws, block)):
        raise ValueError('invalid dimensions')
    starts = rng.integers(0, n, size=(draws, math.ceil(n / block), 1))
    return ((starts + np.arange(block)) % n).reshape(draws, -1)[:, :n]


def compute_from_indices(groups, indices):
    """Small CPU reference: supplied per-period indices, preserving all metrics."""
    if len(groups) != 3 or len(indices) != 3:
        raise ValueError('three periods required')
    estimates = []
    for group, ix in zip(groups, indices):
        group = np.asarray(group, dtype=float); ix = np.asarray(ix)
        if (group.ndim != 2 or group.shape[1] != 5 or ix.ndim != 2
                or ix.shape[1] != len(group) or not np.issubdtype(ix.dtype, np.integer)
                or (ix < 0).any() or (ix >= len(group)).any()):
            raise ValueError('invalid group or indices')
        sums = group[ix].sum(axis=1)
        if not np.isfinite(sums).all() or (sums[:, -1] <= 0).any():
            raise ValueError('invalid denominator')
        estimates.append(sums[:, :4] / sums[:, -1, None])
    if len({len(x) for x in estimates}) != 1:
        raise ValueError('different replicate counts')
    return np.concatenate([*estimates, estimates[2] - estimates[0]], axis=1)


def reference(values, *, sizes, draws, block, seed):
    """Small numpy reference on already projected synthetic rows only."""
    groups = _groups(np.asarray(values, dtype=float), sizes)
    rng = np.random.default_rng(seed)
    indices = [index_blocks_numpy(rng, n=len(g), draws=draws, block=block) for g in groups]
    return compute_from_indices(groups, indices)


def run(rows, *, draws=DRAWS, chunk=CHUNK, seed=SEED, device='cuda'):
    """Run both resampling schemes on torch CUDA; output only aggregates."""
    import torch
    if device != 'cuda' or not torch.cuda.is_available():
        raise RuntimeError('CUDA required; use reference only for small synthetic cases')
    if type(draws) is not int or draws < 1 or type(chunk) is not int or chunk < 1:
        raise ValueError('invalid draws or chunk')
    values = _project(rows)
    groups = _groups(values, SEGMENTS)
    point = compute_from_indices(groups, [np.arange(len(g))[None, :] for g in groups])[0]
    expected_n = [int(g[:, -1].sum()) for g in groups]
    tensors = [torch.as_tensor(g, dtype=torch.float64, device=device) for g in groups]
    out = {'schema': 'au-partner-time-stability-v1', 'historical_only': True,
           'promotion_allowed': False, 'days': list(SEGMENTS), 'races': expected_n,
           'metrics': list(METRICS), 'periods': [*PERIODS, 'late_minus_early'],
           'point': point.tolist(), 'levels': list(LEVELS), 'family_size': 16,
           'draws': draws, 'seed': seed, 'chunk': chunk, 'uncertainty': {}}
    for block in (1, 7):
        rng = torch.Generator(device=device).manual_seed(seed + block)
        samples = np.empty((draws, 16), dtype=np.float64)
        for begin in range(0, draws, chunk):
            size = min(chunk, draws - begin)
            ratios = []
            for g in tensors:
                n = len(g)
                starts = torch.randint(n, (size, math.ceil(n / block), 1), generator=rng, device=device)
                ix = ((starts + torch.arange(block, device=device)) % n).reshape(size, -1)[:, :n]
                sums = g[ix].sum(dim=1)
                if not bool(torch.isfinite(sums).all()) or bool((sums[:, -1] <= 0).any()):
                    raise ValueError('invalid resample denominator')
                ratios.append(sums[:, :4] / sums[:, -1:])
            samples[begin:begin + size] = torch.cat([*ratios, ratios[2] - ratios[0]], dim=1).cpu().numpy()
        out['uncertainty'][str(block)] = np.quantile(samples, LEVELS, axis=0).tolist()
    return out
