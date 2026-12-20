"""Block intervals for eight paired AU contrasts. Input has no dates or runners."""
import json
import math

DAYS = 86
NTESTS = 8
SEED = 122085
HITS = 1127
DRAWS = 262144


def checked(rows):
    if type(rows) is not list or len(rows) != DAYS:
        raise ValueError("wrong cohort")
    matrix = []
    for row in rows:
        if type(row) is not list or len(row) != NTESTS + 1:
            raise ValueError("invalid dimension")
        total = row[-1]
        if type(total) is not int or not 1 <= total <= 100:
            raise ValueError("invalid daily count")
        clean = []
        for i, v in enumerate(row[:-1]):
            if type(v) not in (int, float) or abs(v) > 100 * total or not math.isfinite(v):
                raise ValueError("invalid contrast")
            if i % 4:
                if type(v) is not int or abs(v) > total:
                    raise ValueError("invalid paired difference")
                clean.append(v)
            else:
                clean.append(round(v, 12))
        matrix.append(clean + [total])
    if sum(row[-1] for row in rows) != HITS:
        raise ValueError("unexpected count")
    return matrix


def intervals(rows, block, *, device="cuda", draws=DRAWS, chunk=4096):
    import torch
    if type(block) is not int or block not in (1, 7):
        raise ValueError("invalid block")
    values = torch.tensor(checked(rows), dtype=torch.float64, device=device)
    def means(sample):
        totals = sample.sum(dim=-2)
        return totals[..., :NTESTS] / totals[..., NTESTS:]
    generator = torch.Generator(device=device).manual_seed(SEED + block)
    parts = []
    shifts = torch.arange(block, device=device)
    for start in range(0, draws, chunk):
        n = min(chunk, draws - start)
        idx = torch.randint(DAYS, (n, math.ceil(DAYS / block)), device=device, generator=generator)
        order = (idx[:, :, None] + shifts[None, None, :]).reshape(n, -1)[:, :DAYS] % DAYS
        parts.append(means(values[order]))
    boot = torch.cat(parts)
    qs = torch.tensor([.025, .975, .025 / NTESTS, 1 - .025 / NTESTS],
                      dtype=torch.float64, device=device)
    limits = torch.quantile(boot, qs, dim=0).cpu().tolist()
    return {'block': block, 'draws': draws, 'estimate': means(values).cpu().tolist(),
            'ordinary': limits[:2], 'family': limits[2:]}


def report(rows):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("GPU required for the remote job")
    return {'study': 'conditional-partner-v1', 'research_only': True, 'gpu': torch.cuda.get_device_name(),
            'days': DAYS, 'denominator': HITS, 'results': [intervals(rows, b) for b in (1, 7)]}
