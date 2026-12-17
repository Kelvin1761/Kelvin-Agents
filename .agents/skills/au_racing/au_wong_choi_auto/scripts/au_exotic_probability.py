"""AU exotic research primitives.

Lambdas are fitted to same-day early-market pi; at runtime they apply to
combined win p. This module does not schedule, publish, or place bets.
"""
from __future__ import annotations

import itertools
import math
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

_SHARED = Path(__file__).resolve().parents[3] / 'shared_racing' / 'scripts'
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
import devig
from exotic_probability import fit_lambdas, ipf, joint, project_top2, project_top3
import au_early_prices as early


def early_market(path, day, race, numbers):
    """Use eval.py's same-day latest pre-10:30 snapshot and power devig."""
    import json
    try:
        choices = []
        for snap in json.loads(Path(path).read_text()).get('snapshots', []):
            try:
                dt = datetime.fromisoformat(snap['captured_at'].replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=ZoneInfo('Australia/Sydney'))
                if early.before_cutoff(dt, day):
                    choices.append(dt)
            except (KeyError, ValueError, TypeError):
                continue
        if not choices or max(choices).astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day:
            return None
        quotes = early.early_prices(Path(path), day).get(str(race), {})
        odds = [quotes[str(n)] for n in numbers]
        if not all(math.isfinite(x) for x in odds):
            return None
        return np.asarray(devig.power(odds).probabilities)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def fit_before(races, day, odds_index):
    """Fit prior races with complete four-place results; report exclusions.

    Each input supplies date, meeting, race and rows (n, name, pos), already
    identity-matched to the authoritative results. Dead heats are excluded.
    """
    date.fromisoformat(day)
    train, counts = [], {'prior_races': 0, 'invalid_result': 0, 'unpriced': 0}
    for race in races:
        if not ('2026-08-05' <= race['date'] < day):
            continue
        counts['prior_races'] += 1
        rows = race['rows']
        try:
            numbers = [str(r['n']) for r in rows]
            names = [r['name'].strip().casefold() for r in rows]
            pos = [int(r['pos']) for r in rows]
            if (len(rows) < 4 or len(set(numbers)) != len(rows) or
                    len(set(names)) != len(rows) or not all(names) or
                    any(pos.count(i) != 1 for i in range(1, 5)) or
                    any(p < 1 for p in pos)):
                raise ValueError('invalid result')
            # Any tied placing is excluded, including below fourth.
            if len(set(pos)) != len(pos):
                raise ValueError('dead heat')
            order = [pos.index(i) for i in range(1, 5)]
        except (KeyError, TypeError, ValueError):
            counts['invalid_result'] += 1
            continue
        path = odds_index.get(race['meeting'])
        pi = early_market(path, race['date'], race['race'], numbers) if path else None
        if pi is None:
            counts['unpriced'] += 1
            continue
        train.append({'x': np.log(pi), 'n': len(rows), 'order': order, 'date': race['date']})
    if not train:
        raise ValueError('no eligible prior races')
    values = fit_lambdas(train, 1., places=4)
    return {'fit_until': max(r['date'] for r in train), 'n_races': len(train),
            'lambda2': values[0], 'lambda3': values[1], 'lambda4': values[2],
            'coverage': counts, 'meta': 'λ 用早價 π 擬合；runtime 套喺合併 p'}


def probabilities(numbers, win, place, fit, meeting_date, *, place_k=None):
    """Calculate ordered and unordered combinations for a strictly prior fit."""
    if date.fromisoformat(fit['fit_until']) >= date.fromisoformat(meeting_date):
        raise ValueError('fit must be strictly prior')
    numbers = list(numbers)
    p = np.asarray(win, dtype=float)
    n = len(numbers)
    if (n < 4 or len(set(numbers)) != n or p.shape != (n,) or
            not np.all(np.isfinite(p)) or np.any(p <= 0) or
            not math.isclose(float(p.sum()), 1, abs_tol=1e-9)):
        raise ValueError('invalid win probabilities')
    gs = [float(fit[f'lambda{i}']) for i in (2, 3, 4)]
    if not all(math.isfinite(x) and 0 <= x <= 2 for x in gs):
        raise ValueError('invalid lambdas')
    if place is not None and place_k not in (2, 3):
        raise ValueError('place_k must identify the place market')
    result = {}
    for k, label in ((2, 'exacta'), (3, 'trifecta'), (4, 'first4')):
        order, weights = joint(p, *gs[:k-1])
        if place is not None and k == place_k:
            top = np.asarray(place, dtype=float)
            if top.shape != (n,) or not np.all(np.isfinite(top)) or np.any(top < 0) or np.any(top > 1):
                raise ValueError('invalid place probabilities')
            target = (project_top2 if k == 2 else project_top3)(top, p)
            weights = ipf(order, weights, p, target)
        result[label] = {tuple(numbers[i] for i in row): float(v) for row, v in zip(order, weights)}
    result['quinella'] = {}
    for a, b in itertools.combinations(numbers, 2):
        result['quinella'][(a, b)] = result['exacta'][(a, b)] + result['exacta'][(b, a)]
    return result


def top_five(distribution):
    return [{'combination': key, 'probability': p, 'fair_odds': 1 / p,
             'indicative_odds': 1 + .8 / p}
            for key, p in sorted(distribution.items(), key=lambda x: (-x[1], x[0]))[:5] if p > 0]
