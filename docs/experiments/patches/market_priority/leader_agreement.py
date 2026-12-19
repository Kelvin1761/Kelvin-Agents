"""In-memory descriptive model/market leader agreement diagnostics."""
from collections import defaultdict
from decimal import Decimal
import math

import numpy as np
from model_priority_audit import _vector


def metrics(model, market, first, second):
    m, p = _vector(model), _vector(market)
    if len(m) != len(p):
        raise ValueError('different field size')
    if (isinstance(first, (bool, np.bool_)) or isinstance(second, (bool, np.bool_))
            or not isinstance(first, (int, np.integer)) or not isinstance(second, (int, np.integer))
            or first == second or min(first, second) < 0 or max(first, second) >= len(m)):
        raise ValueError('bad result')
    if np.sum(m == m.max()) != 1:
        raise ValueError('model leader tied')
    order = np.argsort(-m, kind='stable')
    leader = int(order[0])
    favorite = int(order[np.argmax(p[order])])
    return {'agreed': leader == favorite, 'n': len(m),
            'leader_top2': int(leader in (first, second)), 'leader_win': int(leader == first),
            'model_leader_prob': float(m[leader]), 'market_prob_model_leader': float(p[leader]),
            'market_favorite_prob': float(p[favorite]), 'model_gap': float(m[leader] - m[order[1]]),
            'model_rank_market_fav': int(np.flatnonzero(order == favorite)[0]) + 1}


def _bucket(x):
    if isinstance(x, bool):
        raise ValueError('invalid probability')
    try:
        value = float(x)
    except (ValueError, TypeError, OverflowError):
        raise ValueError('invalid probability') from None
    if not math.isfinite(value) or not 0 < value < 1:
        raise ValueError('invalid probability')
    return int(Decimal(str(value)) // Decimal('0.05'))


def _size(n):
    if type(n) is not int or n < 2:
        raise ValueError('invalid field size')
    return '2-3' if n < 4 else '4-7' if n < 8 else '8-11' if n < 12 else '12+'


def summarize(rows, by):
    """Return descriptive strata and common-support rates; not causal estimates.

    Probability-bin indices denote [index*.05, (index+1)*.05). Overlapping
    strata have weight min(group counts). low_sample means either count < 10.
    """
    if by not in ('A', 'B', 'C'):
        raise ValueError('unknown strata')
    groups = defaultdict(lambda: {'agreed': {'n': 0, 'top2': 0, 'win': 0},
                                  'differs': {'n': 0, 'top2': 0, 'win': 0}})
    for row in rows:
        agreed = row['agreed']
        top2, win = row['leader_top2'], row['leader_win']
        if type(agreed) is not bool or type(top2) is not int or type(win) is not int or top2 not in (0, 1) or win not in (0, 1) or win > top2:
            raise ValueError('invalid outcome')
        size = _size(row['n'])
        a, b = _bucket(row['model_leader_prob']), _bucket(row['market_prob_model_leader'])
        key = (a, size) if by == 'A' else (b, size) if by == 'B' else (a, b, size)
        group = groups[key]['agreed' if agreed else 'differs']
        group['n'] += 1
        group['top2'] += top2
        group['win'] += win
    strata = []
    overlap_races = uncovered_agreed = uncovered_differs = weight = 0
    totals = {f'{group}_{outcome}': 0. for group in ('agreed', 'differs') for outcome in ('top2', 'win')}
    for key, group in sorted(groups.items()):
        a, d = group['agreed'], group['differs']
        both = bool(a['n'] and d['n'])
        if both:
            overlap_races += a['n'] + d['n']
            w = min(a['n'], d['n'])
            weight += w
            for side, side_counts in (('agreed', a), ('differs', d)):
                for outcome in ('top2', 'win'):
                    totals[f'{side}_{outcome}'] += w * side_counts[outcome] / side_counts['n']
        else:
            uncovered_agreed += a['n']
            uncovered_differs += d['n']
        strata.append({'key': key, 'agreed': a, 'differs': d, 'overlap': both,
                       'low_sample': min(a['n'], d['n']) < 10})
    return {'by': by, 'strata': strata, 'overlap_strata': sum(s['overlap'] for s in strata),
            'overlap_races': overlap_races, 'uncovered_agreed': uncovered_agreed,
            'uncovered_differs': uncovered_differs,
            'standardized': {'weight': weight, **{k: v / weight if weight else None for k, v in totals.items()}}}
