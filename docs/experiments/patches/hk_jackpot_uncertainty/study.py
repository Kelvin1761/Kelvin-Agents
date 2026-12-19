"""Predefined descriptive paired-coverage uncertainty, HKJC frozen dev only.

No returns, prices, predictions, betting recommendations or production writes.
Whole meeting is the bootstrap unit; unavailable combinations are excluded.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/scripts'))
import jackpot_diagnostic as canonical
from leader_payoff_diagnostic import freeze
from jackpot_simulation import combinations

SEED = 20261220
DRAWS = 32768
OUTPUT = Path('/private/tmp/wc-1219-progress/jackpot30-daily.json')
EXPECTED = {'tt': (175, 2, 0), 'dt': (782, 44, 51)}


def daily_counts(hits):
    """One [eligible, box-only, banker-only, both, neither] vector per meeting."""
    out = [0, 0, 0, 0, 0]
    for box, banker in hits:
        if type(box) is not bool or type(banker) is not bool:
            raise ValueError('invalid paired outcome')
        out[0] += 1
        out[1 if box and not banker else 2 if banker and not box else 3 if box else 4] += 1
    return out


def paired(legs):
    if min(len(r['picks']) for r in legs) < 6:
        raise ValueError('common field incomplete')
    box = all(canonical.covered(r['picks'], r['finish'], 5, 0) for r in legs)
    banker = all(canonical.covered(r['picks'], r['finish'], 6, 1) for r in legs)
    return box, banker


def bootstrap(rows, *, draws=DRAWS, seed=SEED, chunk=128):
    a = np.asarray(rows)
    if (a.ndim != 2 or a.shape[1] != 5 or not len(a) or not np.issubdtype(a.dtype, np.integer)
            or (a < 0).any() or not np.array_equal(a[:, 0], a[:, 1:].sum(axis=1))
            or type(draws) is not int or draws < 1 or type(chunk) is not int or chunk < 1):
        raise ValueError('invalid meeting counts')
    totals = a.sum(axis=0)
    if totals[0] == 0:
        raise ValueError('no eligible events')
    rng = np.random.default_rng(seed)
    diffs, excluded = [], 0
    for start in range(0, draws, chunk):
        index = rng.integers(0, len(a), size=(min(chunk, draws-start), len(a)))
        sample = a[index].sum(axis=1)
        valid = sample[:, 0] > 0
        excluded += int((~valid).sum())
        diffs.extend(((sample[valid, 1] - sample[valid, 2]) / sample[valid, 0]).tolist())
    if not diffs:
        raise ValueError('all bootstrap draws lack eligible events')
    return {'meetings': len(a), 'meetings_with_eligible': int((a[:, 0] > 0).sum()),
            'eligible': int(totals[0]), 'box_only': int(totals[1]), 'banker_only': int(totals[2]),
            'both': int(totals[3]), 'neither': int(totals[4]),
            'box_hits': int(totals[1] + totals[3]), 'banker_hits': int(totals[2] + totals[3]),
            'difference_box_minus_banker': float((totals[1]-totals[2])/totals[0]),
            'bootstrap_ci95': [float(x) for x in np.quantile(diffs, [.025, .975])],
            'draws': draws, 'zero_denominator_draws': excluded, 'seed': seed}


def coverage_by_season(days, race_dates):
    if any(len(rows) != len(race_dates) for rows in days.values()):
        raise ValueError('meeting alignment mismatch')
    out = defaultdict(lambda: {'dev_meetings': 0, 'tt_meetings': 0, 'dt_meetings': 0, 'dt_events': 0})
    for index, day in enumerate(race_dates):
        year, month = int(day[:4]), int(day[5:7])
        start = year if month >= 9 else year - 1
        item = out[f'{start}-{start + 1}']
        item['dev_meetings'] += 1
        item['tt_meetings'] += bool(days['tt'][index][0])
        item['dt_meetings'] += bool(days['dt'][index][0])
        item['dt_events'] += days['dt'][index][0]
    return dict(sorted(out.items()))


def collect(path, source, extra):
    if combinations(5, 0) != 10 or combinations(6, 1) != 10:
        raise ValueError('strategy definition changed')
    frozen, rejected = freeze(path, pick_count=6)
    grouped = defaultdict(dict)
    for race in frozen:
        grouped[race['date']][race['race']] = race
    if len(grouped) != 352 or len(frozen) != 3156 or dict(rejected) != {'field_or_identity': 68, 'invalid_positions': 99}:
        raise ValueError('dev census mismatch')
    days = {'tt': [], 'dt': []}
    issues = Counter()
    for day, card in sorted(grouped.items()):
        accepted, events = canonical.read_meeting(day, card, source, extra, issues)
        issues['race_verified'] += len(accepted)
        daily = {'tt': [], 'dt': []}
        triple = [n for n, e in events.items() if 'TT' in e or 'TT_CONSOLATION' in e]
        if len(triple) == 1:
            try:
                legs = canonical.consecutive(accepted, triple[0], 3)
                canonical.check_triple(legs, events[triple[0]])
                daily['tt'].append(paired(legs))
                issues['triple_complete'] += 1
            except (KeyError, ValueError):
                issues['unverified_legs_or_payout'] += 1
        else:
            issues['no_unique_announcement'] += 1
        for n, pools in events.items():
            for key, values in pools.items():
                if key.endswith('孖T'):
                    try:
                        legs = canonical.consecutive(accepted, n, 2)
                        expected = [tuple(sorted(r['finish'])) for r in legs]
                        if len(values) != 1 or not canonical._valid(values[0], expected):
                            raise ValueError('invalid double')
                        daily['dt'].append(paired(legs))
                    except (KeyError, ValueError):
                        issues['unverified_double'] += 1
        for pool in days:
            days[pool].append(daily_counts(daily[pool]))
    if sum(issues[k] for k in ('triple_complete', 'unverified_legs_or_payout', 'no_unique_announcement')) != 352:
        raise ValueError('invalid coverage accounting')
    summaries = {name: bootstrap(rows) for name, rows in days.items()}
    for name, expected in EXPECTED.items():
        item = summaries[name]
        if (item['eligible'], item['box_hits'], item['banker_hits']) != expected:
            raise ValueError('frozen historical totals mismatch: ' + name)
    return days, summaries, dict(issues), coverage_by_season(days, sorted(grouped))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dev', type=Path, required=True)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--extra', type=Path, required=True)
    p.add_argument('--no-output', action='store_true', help='print aggregate only; do not create anonymous daily file')
    args = p.parse_args()
    days, summary, coverage, seasons = collect(args.dev, args.source, args.extra)
    if not args.no_output:
        if OUTPUT.is_symlink() or OUTPUT.exists():
            raise FileExistsError('anonymous output already exists or is a symlink')
        # One vector per meeting per pool; same anonymous chronological order.
        with OUTPUT.open('x', encoding='utf-8') as f:
            json.dump(days, f, separators=(',', ':'))
    print(json.dumps({'summary': summary, 'coverage': coverage, 'seasons': seasons, 'historical_only': True}, indent=2))


if __name__ == '__main__':
    main()
