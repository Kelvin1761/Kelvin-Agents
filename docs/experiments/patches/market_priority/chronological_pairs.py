"""EXP-20261220-111. Perturb observed days without reversing the order of training."""
import json
import math

from stage_two_blocks import DAYS, DIGEST, DRAWS, ENDPOINTS, GRIDS, SKIP, TESTS, check


SEED = 122111
PRIOR_END = DAYS - 8
TRAIN = SKIP - 7


def controls():
    return [[1] * DAYS, [int(i % 3 == 0) * 3 for i in range(DAYS)],
            [int(i >= 35) for i in range(DAYS)], [(i * 17) % 5 for i in range(DAYS)]]


def accelerated(rows):
    import torch
    data = check(rows)
    if not torch.cuda.is_available():
        raise RuntimeError('no accelerated device')
    dtype = torch.float64
    device = torch.device("cuda")
    x = torch.tensor(data, device=device, dtype=dtype)
    daily = x[:, 1:].reshape(DAYS, 3, GRIDS, ENDPOINTS)
    diag = daily[..., 2:].diagonal(dim1=-2, dim2=-1).contiguous()
    pooled = daily[..., :2].sum(-1)
    separated = daily[:, 0, :, :2].transpose(1, 2)
    inputs = torch.cat([diag, pooled, separated], dim=1)
    penalty = 0.5 * ((torch.arange(GRIDS, device=device, dtype=dtype)-8)/4).square()
    penalty2 = (penalty[:, None]+penalty[None, :]).flatten()
    order = sorted(range(GRIDS), key=lambda i: (abs(i - 8), i))
    pair_order = sorted(range(GRIDS**2), key=lambda i: (
        (i//GRIDS-8)**2+(i%GRIDS-8)**2, abs(i//GRIDS-8), i))
    one = torch.tensor(order, device=device)
    two = torch.tensor(pair_order, device=device)
    grid = daily[:, 0, :, 2:].flatten(1).contiguous()

    # Preorder columns to make all integer and empty-window ties deterministic.
    past = inputs[:PRIOR_END].index_select(-1, one).contiguous()
    pair = grid[:PRIOR_END].index_select(-1, two).contiguous()
    costs, costs2 = penalty[one], penalty2[two]
    days = torch.arange(SKIP, DAYS, device=device)
    bases = torch.arange(3, device=device)
    counts = x[SKIP:, 0]

    def refit(weights):
        earlier = weights[:, :PRIOR_END]
        # Position j in the future grid uses indices <= j+20, including its last
        # training day. The next seven observations are never used in that fit.
        a = (earlier[..., None, None]*past).cumsum(1)[:, TRAIN-1:]
        chosen = one[(a+costs).argmin(-1)]
        s = (earlier[..., None]*pair).cumsum(1)[:, TRAIN-1:]
        joint = two[(s+costs2).argmin(-1)]
        w = weights[:, SKIP:]
        den = w @ counts
        if (den <= 0).any():
            raise ValueError('no test exposure')
        def reduce(y):
            return (y * w[..., None]).sum(1) / den[:, None]
        direct = reduce(diag[days[:, None], bases, chosen[..., :3]])
        combined = reduce(diag[days[:, None], bases, chosen[..., 3:6]])
        extra = reduce(torch.stack([
            grid[days, joint], diag[days, 0, 8].expand_as(w),
            grid[days, chosen[..., 6]*GRIDS+chosen[..., 7]]], dim=-1))
        return torch.cat([direct-combined, (extra[:, 0]-direct[:, 0])[:, None],
                          (direct[:, 0]-extra[:, 1])[:, None], direct[:, :1]-direct[:, 1:],
                          (direct[:, 0]-extra[:, 2])[:, None]], dim=-1)

    levels = [.025/TESTS, .025, .975, 1-.025/TESTS]
    q = torch.tensor(levels, device=device, dtype=dtype)
    checks = refit(torch.tensor(controls(), device=device, dtype=dtype)).tolist()
    out = {'gpu': torch.cuda.get_device_name(0), 'study': 'chronological-111', 'digest': DIGEST,
           'levels': levels, 'draws': DRAWS, 'seed': SEED, 'point': checks[0], 'controls': checks}
    for size in (1, 7):
        rng = torch.Generator(device=device).manual_seed(SEED+size)
        estimates = []
        for i in range(0, DRAWS, 512):
            n = min(DRAWS-i, 512)
            starts = torch.randint(DAYS, (n, math.ceil(DAYS/size), 1), generator=rng, device=device)
            idx = ((starts+torch.arange(size, device=device)) % DAYS).flatten(1)[:, :DAYS]
            # A day may be sampled many times but is always evaluated on its real day.
            weights = torch.zeros((n, DAYS), dtype=torch.long, device=device)
            weights.scatter_add_(1, idx, torch.ones_like(idx))
            estimates.append(refit(weights.to(dtype)))
        z = torch.cat(estimates)
        if z.shape != (DRAWS, TESTS) or not torch.isfinite(z).all():
            raise ValueError('bad draws')
        bounds = torch.quantile(z, q, dim=0)
        dev = torch.stack([(torch.quantile(part, q, dim=0)-bounds).abs().amax(0) for part in z.chunk(4)])
        out[str(size)] = {'bounds': bounds.tolist(), 'max_deviation': dev.amax(0).tolist()}
    return out


if __name__ == '__main__':
    anonymous = None
    print('WC_C111 ' + json.dumps(accelerated(anonymous), allow_nan=False))
