"""Synthetic three-leg coverage and rare-event sensitivity. No race data."""
import json
import math

SEED = 20261219
BATCH = 65536
REPETITIONS = 64
STRATEGIES = ((5, 0), (6, 1), (5, 1), (5, 2))


def combinations(field, bankers):
    if bankers not in (0, 1, 2) or field < 3:
        raise ValueError('invalid banker count or pool')
    return math.comb(field - bankers, 3 - bankers)


def exact_uniform(n, field, bankers):
    return (combinations(field, bankers) / math.comb(n, 3)) ** 3


def scenario(n, slope, shared_shock, repeats, device):
    """Sequential discounted choice. A shared card shock tests independent-leg assumptions."""
    import torch
    ranks = torch.arange(n, dtype=torch.float32, device=device)
    count = torch.zeros((len(STRATEGIES), 3), device=device, dtype=torch.int64)
    for _ in range(repeats):
        # Positive slope: top-ranked runners are more likely, without a market
        # or real entrants. Shock is common to all three legs of this meeting.
        shock = torch.randint(0, 2, (BATCH, 1, 1), device=device) * 2 - 1
        logits = (-(slope + shared_shock * shock.float()) * ranks).expand(-1, 3, n).clone()
        podium = []
        for discount in (1., .75, .65):
            # Gumbel-max sampling with replacement prevented by the mask.
            choice = (logits * discount - torch.empty_like(logits).exponential_().log_()).argmax(dim=2)
            podium.append(choice)
            logits.scatter_(2, choice[:, :, None], -float('inf'))
        finish = torch.stack(podium, dim=-1)
        last = finish.amax(dim=-1)
        first_two = (finish < 2).sum(dim=-1)
        first = (finish == 0).any(dim=-1)
        for idx, (field, bankers) in enumerate(STRATEGIES):
            covered = last < field
            if bankers:
                covered &= first if bankers == 1 else first_two == 2
            count[idx] += covered.long().cumprod(dim=1).sum(dim=0)
    total = BATCH * repeats
    stats = []
    for (field, bankers), (one, two, three) in zip(STRATEGIES, count.tolist()):
        expected = total * exact_uniform(n, field, bankers)
        if not slope and not shared_shock:
            for attempts, hits in enumerate((one, two, three), 1):
                p = (combinations(field, bankers) / math.comb(n, 3)) ** attempts
                if abs(total * p - hits) > 7 * math.sqrt(total*p*(1-p)) + 1:
                    raise ArithmeticError("synthetic simulation disagrees with exact uniform probabilities")
        stats.append(dict(selected=field, bankers=bankers, lines=combinations(field, bankers)**3,
                          one=one, first_two=two, all_three=three,
                          independent_three_estimate=(one/total)**3,
                          uniform_expected=round(expected, 3)))
    return dict(n=n, slope=slope, shock=shared_shock, trials=total, result=stats)


def main():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("GPU not available for this simulation")
    print('start', torch.cuda.get_device_name(0), SEED, flush=True)
    torch.manual_seed(SEED)
    for n in (10, 12, 14):
        for slope, shock in ((0., 0.), (.15, 0.), (.30, 0.), (.30, .18)):
            row = scenario(n, slope, shock, REPETITIONS, 'cuda')
            print('SIM_RESULT', json.dumps(row, sort_keys=True, separators=(',', ':')), flush=True)
    print('complete', flush=True)


if __name__ == '__main__':
    main()
