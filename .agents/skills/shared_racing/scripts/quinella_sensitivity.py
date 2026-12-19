"""Descriptive AU dev-only fixed-win sensitivity, EXP-20261219-10."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.stats import t

import devig
from exotic_probability import joint
from fixed_q_diagnostic import band
from leader_gap import classify_gap
from market_assist_diagnostic import SHA, snapshot
from model_probability import fit_win, win_probs, WARMUP_DAYS


def power():
    rng = np.random.default_rng(20261220)
    daily = rng.normal(0., .05, (10000, 85))
    se = daily.std(axis=1, ddof=1) / np.sqrt(daily.shape[1])
    return {str(d): float(np.mean(np.abs((daily.mean(axis=1) + d) / se) > t.ppf(.975, 84)))
            for d in (0., .005, .01, .02)}

def prices(index, meeting, day, root):
    expected = index.get(meeting)
    if not expected:
        return 'no_archived_price'
    paths = [p for p in (root / meeting / 'Odds.json', root / 'Archive' / meeting / 'Odds.json') if p.is_file()]
    if len(paths) != 1:
        raise ValueError('missing or ambiguous archived prices')
    check = {}
    try:
        data = snapshot(paths[0], day, check)
    except (KeyError, ValueError, TypeError, AttributeError):
        data = 'no_snapshot'
    if check.get(meeting) != expected:
        raise ValueError('dev price digest changed')
    return data


def valid(rows, size):
    if len(rows) != size or size < 4:
        return False
    if any(len({str(r[k]) for r in rows}) != size for k in ('n', 'name', 'pos')):
        return False
    if any(type(r['pos']) is not int or r['pos'] < 1 or not math.isfinite(float(r['ability'])) for r in rows):
        return False
    scores = sorted(float(r['ability']) for r in rows)
    return scores[-1] != scores[-2] and {1, 2}.issubset(r['pos'] for r in rows)


def profiles(scores, odds, beta):
    if (len(odds) != len(scores) or not math.isfinite(beta) or beta <= 0
            or any(type(x) not in (float, int) or not math.isfinite(x) or x <= 1 for x in odds)):
        raise ValueError('bad input')
    leaders = sorted(scores, reverse=True)[:2]
    level = band(classify_gap(*leaders, 'au')['gap'])
    share = {'S': .25, 'A': .15, 'B': .08, 'C': 0.}[level]
    model = win_probs(scores, beta)
    pure = np.asarray(devig.power(odds).probabilities)
    return level, {
        'power': (pure, 1.), 'proportional': (np.asarray(devig.proportional(odds).probabilities), 1.),
        'shin': (np.asarray(devig.shin(odds).probabilities), 1.),
        'model': (model, 1.), 'model90': (.9 * model + .1 * pure, 1.),
        'graded': ((1-share) * pure + share * model, 1.),
        'discount': (pure, .75)
    }


def measure(f, g, first, second, leader):
    n = len(f)
    if not np.isfinite(f).all() or not np.all(f > 0) or not np.isclose(f.sum(), 1., rtol=0, atol=1e-9):
        raise ValueError('non-normalized probabilities')
    order, weights = joint(f, g)
    mat = np.zeros((n, n))
    mat[order[:, 0], order[:, 1]] = weights
    pairs = np.triu(mat + mat.T, 1)
    if (not np.isfinite(pairs).all() or np.min(pairs) < 0 or abs(pairs.sum() - 1) > 1e-9):
        raise ValueError('invalid pair distribution')
    key = tuple(sorted([first, second]))
    best = np.unravel_index(np.argmax(pairs), pairs.shape)
    top = int(best == key)
    mass = float(pairs[best])
    return np.array([-math.log(pairs[key]), -math.log(f[first]), top,
                     int(np.argmax(f) != leader), pairs[leader, :].sum() + pairs[:, leader].sum(),
                     int(leader in key), (mass - top)**2, (.95*mass - top)**2, (.92*mass - top)**2, mass])


def summarize(observations):
    methods = list(observations[0][2])
    days = sorted({d for d, _, _ in observations})
    index = {d: i for i, d in enumerate(days)}
    dmat = np.zeros((len(days), len(methods) + 1))
    all_values = []
    for d, _, result in observations:
        values = np.array([result[k] for k in methods])
        dmat[index[d], :-1] += values[:, 0] - result['power'][0]
        dmat[index[d], -1] += 1
        all_values.append(values)
    out = np.array(all_values)
    averages = np.mean(out, axis=0)
    rng = np.random.default_rng(20261220)
    draws = dmat[rng.integers(0, len(days), (2000, len(days)))].sum(axis=1)
    ci = np.quantile(draws[:, :-1]/draws[:, -1, None], [.025, .975], axis=0)
    labels = ['q_nll', 'win_nll', 'top_q_hit', 'win_argmax_changed', 'leader_top2_pred', 'leader_top2_actual',
              'best_brier', 'stress5_brier', 'stress8_brier', 'top_q_pred']
    main, bands = {}, {}
    for i, name in enumerate(methods):
        main[name] = {**dict(zip(labels, averages[i].tolist())),
                      'difference_from_power_ci': ci[:, i].tolist()}
    for level in 'SABC':
        match = [i for i, (_, k, _) in enumerate(observations) if k == level]
        if match:
            sub = np.mean(out[match], axis=0)
            bands[level] = {'n': len(match), 'actual': float(sub[0, 5]),
                            'expected': dict(zip(methods, sub[:, 4].tolist()))}
    return {'paired_races': len(observations), 'days': len(days), 'results': main, 'bands': bands}

def run(path, audit, root, *, observe=None, observe_level=None):
    raw = path.read_bytes()
    previous = json.loads(audit.read_bytes())['diagnostic']
    if hashlib.sha256(raw).hexdigest() != SHA or previous['source_sha256'] != SHA:
        raise ValueError('unrecognized dev pack')
    hashes = previous['odds_file_sha256_by_meeting']
    if len(hashes) != 549:
        raise ValueError('incomplete dev price index')
    days, ignored, cache, seen = defaultdict(list), Counter(), {}, set()
    for race in json.loads(raw)['races']:
        day, meeting = race['date'], race['meeting']
        key = (meeting, race['race'])
        if (not '2026-08-05' <= day <= '2026-11-23' or Path(meeting).name != meeting
                or not meeting.startswith(day) or key in seen):
            raise ValueError('duplicate, unsafe or non-dev race')
        seen.add(key)
        if not valid(race['rows'], race['field']):
            ignored['field_or_order'] += 1
            continue
        days[day].append(race)
    if sum(map(len, days.values())) != 4127:
        raise ValueError('different replay denominator')
    train, data = [], []
    for i, day in enumerate(sorted(days)):
        if i < WARMUP_DAYS:
            ignored['warmup'] += len(days[day])
        else:
            beta = fit_win(train)
            if not math.isfinite(beta) or beta <= 0 or train[-1]['date'] >= day:
                raise ValueError('bad calibration')
            for race in days[day]:
                meeting = race['meeting']
                if meeting not in cache:
                    cache[meeting] = prices(hashes, meeting, day, root)
                snap = cache[meeting]
                if isinstance(snap, str):
                    ignored[snap] += 1
                    continue
                field = race['rows']
                ids = [str(row['n']) for row in field]
                book = (snap.get('races') or {}).get(str(race['race'])) or {}
                if not isinstance(book, dict) or set(book) != set(ids):
                    ignored['field_mismatch'] += 1
                    continue
                scores = [float(row['ability']) for row in field]
                pos = [row['pos'] for row in field]
                try:
                    odds = [book[n]['Sportsbet-FixedWin'] for n in ids]
                    level, predictors = profiles(scores, odds, beta)
                except (KeyError, ValueError, TypeError, OverflowError, RuntimeError):
                    ignored['bad_book'] += 1
                    continue
                result = {k: measure(f, g, pos.index(1), pos.index(2), int(np.argmax(scores)))
                          for k, (f, g) in predictors.items()}
                data.append((day, level, result))
                if observe is not None:
                    # Only the already paired race is exposed; no raw quotes,
                    # names, runner ids or held-out records.
                    observe(day, predictors['model'][0].copy(), predictors['power'][0].copy(),
                            pos.index(1), pos.index(2))
                if observe_level is not None:
                    observe_level(day, level, predictors['model'][0].copy(),
                                  predictors['power'][0].copy(), pos.index(1), pos.index(2))
        train.extend(days[day])
    if len(data) + sum(ignored.values()) != len(seen):
        raise ValueError('denominator mismatch')
    return dict(input_races=len(seen), ignored=dict(ignored), price_index_sha256=hashlib.sha256(
        json.dumps(hashes, sort_keys=True).encode()).hexdigest(), **summarize(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--power-only', action='store_true')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--price-audit', type=Path)
    parser.add_argument('--au-root', type=Path)
    args = parser.parse_args()
    out = {'power': power()}
    if not args.power_only:
        if not all((args.source, args.price_audit, args.au_root)):
            parser.error('supply the three dev paths or use --power-only')
        out['audit'] = run(args.source, args.price_audit, args.au_root)
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
