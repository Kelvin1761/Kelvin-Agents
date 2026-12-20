"""EXP-20261220-104. Refit from strictly earlier daily aggregates on every draw."""
import hashlib
import json
import math

DAYS, RACES, GRIDS, TESTS = 86, 2422, 21, 8
SKIP, ENDPOINTS, DRAWS, SEED = 28, 23, 262144, 122104
DIGEST = '1c3de726bd4ea8687430701ca357177b38fc07e49e4dbaeb58987311456b3dd6'


def check(rows):
    if type(rows) is not list or len(rows) != DAYS:
        raise ValueError('day count')
    for row in rows:
        if type(row) is not list or len(row) != 1+3*GRIDS*ENDPOINTS:
            raise ValueError('column count')
        n = row[0]
        if type(n) is not int or not 2 <= n <= 250:
            raise ValueError('race count')
        if any(type(x) is not float or not math.isfinite(x) or not 0 < x <= 100*n for x in row[1:]):
            raise ValueError('aggregate range')
    if sum(r[0] for r in rows) != RACES:
        raise ValueError('denominator')
    raw = json.dumps(rows, separators=(',', ':'), allow_nan=False).encode('ascii')
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError('snapshot changed')
    return rows


def resample(rows):
    import torch
    data = check(rows)
    if not torch.cuda.is_available():
        raise RuntimeError('no accelerated device')
    device, fmt = torch.device('cuda'), torch.float64
    x = torch.tensor(data, device=device, dtype=fmt)
    losses = x[:,1:].reshape(DAYS, 3, GRIDS, ENDPOINTS)
    powers = torch.arange(60, 161, 5, dtype=fmt, device=device)/100
    penalty = 0.5*((powers-1)/.20)**2
    order = torch.tensor(sorted(range(GRIDS), key=lambda i:(abs(i-8), i)), device=device)

    training = losses[..., :2].contiguous()
    pairs = losses[..., 2:].contiguous()
    columns = torch.arange(3, device=device)

    def choose(train):
        return order[(train+penalty).index_select(-1, order).argmin(-1)]

    def refit(ids):
        # Compute all three training sums before reading the corresponding future day.
        train = training[ids[:, :78]].cumsum(dim=1)[:, 20:]
        a, b, pooled = choose(train[..., 0]), choose(train[..., 1]), choose(train.sum(-1))
        future = ids[:, SKIP:]
        i = future[..., None]
        separate = pairs[i, columns, a, b].sum(1)
        same = pairs[i, columns, a, a].sum(1)
        shared = pairs[future, 0, pooled[..., 0], pooled[..., 0]].sum(1)
        base = pairs[future, 0, 8, 8].sum(1)
        market = pairs[future, 2, 8, 8].sum(1)
        contrast = torch.stack([
            separate[:, 0]-same[:, 0], separate[:, 0]-base,
            separate[:, 0]-separate[:, 1], separate[:, 0]-market,
            separate[:, 0]-separate[:, 2], separate[:, 1]-same[:, 1],
            separate[:, 2]-same[:, 2], separate[:, 0]-shared], dim=1)
        return contrast / x[:, 0][future].sum(1, keepdim=True)

    levels = [.025/TESTS,.025,.975,1-.025/TESTS]
    q = torch.tensor(levels, device=device, dtype=fmt)
    original = torch.arange(DAYS, device=device).reshape(1, -1)
    rolls = torch.cat([original,original.flip(1),original.roll(9,1),original*3%DAYS])
    checks = refit(rolls).tolist()
    out = {'gpu':torch.cuda.get_device_name(0), 'study':'second-104', 'digest':DIGEST,
           'levels':levels, 'draws':DRAWS, 'seed':SEED, 'point':checks[0], 'controls':checks}
    for size in (1,7):
        rng = torch.Generator(device=device).manual_seed(SEED+size)
        estimates = []
        for i in range(0, DRAWS, 2048):
            starts = torch.randint(DAYS,(min(DRAWS-i,2048),math.ceil(DAYS/size),1),generator=rng,device=device)
            idx = ((starts+torch.arange(size,device=device)) % DAYS).flatten(1)[:, :DAYS]
            estimates.append(refit(idx))
        z = torch.cat(estimates)
        if z.shape != (DRAWS,TESTS) or not torch.isfinite(z).all():
            raise ValueError('bad draws')
        bounds = torch.quantile(z,q,dim=0)
        dev = torch.stack([(torch.quantile(part,q,dim=0)-bounds).abs().amax(0) for part in z.chunk(4)])
        out[str(size)] = {'bounds':bounds.tolist(), 'max_deviation':dev.amax(0).tolist()}
    return out


if __name__ == '__main__':
    anonymous = None
    print('WC_C104 ' + json.dumps(resample(anonymous),allow_nan=False))
