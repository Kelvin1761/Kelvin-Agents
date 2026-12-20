"""Synthetic random counts only. No input files or user data."""
import json
import math

DAYS = 64
PER_DAY = 8
DRAWS = 4095
BATCH = 256
GROUPS = 16
COPIES = 131072
LEVELS = (1, 5)
PRICES = (2, 5, 20)
COMMON = (0, 10, 35)


def law(odds, shared_percent, days=DAYS, width=PER_DAY):
    """Integer coefficients, common denominator 100 * odds**width per day."""
    base = [(100 - shared_percent) * math.comb(width, k) * (odds - 1)**(width-k)
            for k in range(width+1)]
    base[0] += shared_percent * (odds - 1) * odds**(width-1)
    base[width] += shared_percent * odds**(width-1)
    counts = [1]
    for _ in range(days):
        nxt = [0] * (len(counts)+width)
        for i, item in enumerate(counts):
            for j, mass in enumerate(base):
                nxt[i+j] += item * mass
        counts = nxt
    assert sum(counts) == (100 * odds**width)**days
    assert sum(i*c for i,c in enumerate(counts)) * odds == days * width * sum(counts)
    return counts


def threshold(counts, percent):
    denom = sum(counts)
    tail = 0
    for k in reversed(range(len(counts))):
        tail += counts[k]
        if tail * 100 > denom * percent:
            return k + 1
    raise ValueError("invalid tail level")


def flips(data, signs):
    """Each batch uses its own random signs; integer sums are exact in float32."""
    return ((data @ signs) >= data.sum(-1, keepdim=True)).sum(-1) + 1


def trial(odds, shared, torch):
    n = COPIES // BATCH
    assert n * BATCH == COPIES and n % GROUPS == 0
    null = law(odds, shared)
    independent = law(odds, 0)
    cutoffs = [[threshold(dist, percent) for percent in LEVELS] for dist in (independent, null)]
    device = "cuda"
    def rand(*shape):
        return torch.rand(*shape, device=device, dtype=torch.float64)
    blocks = []
    for _ in range(n // GROUPS):
        shape = (GROUPS, BATCH, DAYS)
        individual = (rand(*shape, PER_DAY) < 1/odds).sum(-1)
        identical = (rand(*shape) < 1/odds).long() * PER_DAY
        outcomes = torch.where(rand(*shape) < shared / 100, identical, individual)
        totals = outcomes.sum(-1)
        z = (outcomes * odds - PER_DAY).float()
        signs = torch.randint(2, (GROUPS, DAYS, DRAWS), device=device).float().mul_(2).sub_(1)
        rank = flips(z, signs)
        flags = [totals >= k for pair in cutoffs for k in pair]
        flags.extend(rank * 100 <= (DRAWS+1) * a for a in LEVELS)
        blocks.append(torch.stack(flags, dim=2).double().mean(dim=1))
    fractions = torch.cat(blocks, dim=0)
    means = fractions.mean(0).tolist()
    errors = (fractions.std(0) / math.sqrt(n)).tolist()
    true = [sum(null[k:])/sum(null) for pair in cutoffs for k in pair]
    for p, est, err in zip(true, means, errors):
        assert abs(p-est) <= 6*err + 1/COPIES
    return dict(odds=odds, common=shared, thresholds=cutoffs, exact=true, rates=means, se=errors)


if __name__ == "__main__":
    import torch
    assert torch.cuda.is_available()
    torch.manual_seed(2042026)
    torch.backends.cuda.matmul.allow_tf32 = False
    with torch.inference_mode():
        result = [trial(price, rho, torch) for price in PRICES for rho in COMMON]
    report = dict(gpu=torch.cuda.get_device_name(0), rows=result, copies=COPIES, draws=DRAWS, batch=BATCH)
    print("CLUSTER_NULL", json.dumps(report, allow_nan=False))
