"""EXP-20261220-96. Anonymous paired daily totals. No network or file I/O."""
import hashlib
import json
import math

DAYS, RACES, TESTS, DRAWS, SEED = 86, 2422, 12, 524288, 122096
DIGEST = '1256fc971e2269e2978ffa6147206937505c1ec8f5915db715be2f67ab9bc4c1'


def check(rows):
    if type(rows) is not list or len(rows) != DAYS:
        raise ValueError('day count')
    for row in rows:
        if type(row) is not list or len(row) != TESTS+1:
            raise ValueError('column count')
        n = row[-1]
        if type(n) is not int or not 1 <= n <= 250:
            raise ValueError('race count')
        for j, x in enumerate(row[:-1]):
            if (type(x) not in (float, int) or abs(x) > (n if j % 3 == 2 else 30*n)
                    or not math.isfinite(x)):
                raise ValueError('invalid anonymous total')
    if sum(r[-1] for r in rows) != RACES:
        raise ValueError('denominator')
    raw = json.dumps(rows, separators=(',', ':'), allow_nan=False).encode('ascii')
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError('snapshot changed')
    return rows


def resample(rows):
    import torch
    rows = check(rows)
    if not torch.cuda.is_available():
        raise RuntimeError('no accelerated device')
    x = torch.tensor(rows, dtype=torch.float64, device='cuda')
    levels = [.025/TESTS, .025, .975, 1-.025/TESTS]
    q = torch.tensor(levels, device=x.device, dtype=x.dtype)
    out = {'gpu': torch.cuda.get_device_name(0), 'study': 'leader-only-96',
           'digest': DIGEST, 'levels': levels, 'draws': DRAWS, 'seed': SEED,
           'point': (x[:, :-1].sum(0)/x[:, -1].sum()).tolist()}
    for size in (1, 7):
        rng = torch.Generator(device=x.device).manual_seed(SEED+size)
        estimates = []
        for i in range(0, DRAWS, 4096):
            starts = torch.randint(DAYS, (min(DRAWS-i,4096), math.ceil(DAYS/size), 1),
                                   generator=rng, device=x.device)
            index = ((starts + torch.arange(size, device=x.device)) % DAYS).flatten(1)[:, :DAYS]
            total = x[index].sum(1)
            estimates.append(total[:, :-1]/total[:, -1:])
        z = torch.cat(estimates)
        if z.shape != (DRAWS, TESTS) or not torch.isfinite(z).all():
            raise ValueError('bad draws')
        bounds = torch.quantile(z, q, dim=0)
        dev = torch.stack([(torch.quantile(part, q, dim=0)-bounds).abs().amax(0) for part in z.chunk(4)])
        out[str(size)] = {'bounds': bounds.tolist(), 'max_deviation': dev.amax(0).tolist()}
    return out


if __name__ == '__main__':
    anonymous = None
    print('WC_C96 ' + json.dumps(resample(anonymous), allow_nan=False))
