#!/usr/bin/env python3
"""Partial, conservative DEV diagnostic. No network, no held-out game reads.

Not a full experiment: excluded adjacent indexes and season history, and uses
only within-season available history. Outputs are descriptive, not a verdict.
"""
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import inventory

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
from nba_engine import model
from nba_team_context import opponent_context

STATS = ('PTS', 'REB', 'AST')
FIELDS = model.LOG_FIELDS


def load_games():
    games = []
    day = date(2025, 10, 1)
    while day < inventory.dev_inventory.CUTOFF:
        if inventory.eligible(day) and inventory.eligible(day + timedelta(days=1)):
            events = inventory.espn._read(inventory.espn.cache_root() / 'scoreboard' / f'{day}.json')
            if not isinstance(events, list):
                raise ValueError(f'missing index {day}')
            for event in events:
                if event.get('season_type') != inventory.espn.REGULAR_SEASON or event.get('final') is not True:
                    continue
                gid = event.get('id')
                if not isinstance(gid, str) or not gid.isdigit():
                    raise ValueError('invalid id')
                game = inventory.espn._read(inventory.espn.cache_root() / 'games' / f'{gid}.json')
                if not isinstance(game, dict) or game.get('date') != day.isoformat():
                    raise ValueError(f'missing or inconsistent game {gid}')
                games.append((day.isoformat(), gid, game))
        day += timedelta(days=1)
    if len({gid for _, gid, _ in games}) != len(games):
        raise ValueError('duplicate games')
    return sorted(games)


def rows_for_games(games):
    histories = defaultdict(list)
    errors = defaultdict(list)
    teamrows = []
    output = []
    for day in sorted({x[0] for x in games}):
        season = f'{day[:4]}-{(int(day[:4])+1)%100:02d}' if day[5:] >= '10-01' else f'{int(day[:4])-1}-{int(day[:4])%100:02d}'
        # No use of excluded games, including the previous season.
        current = [r for r in teamrows if r['_season'] == season]
        bundle = {'tables': {'Regular Season': {'status': 'available', 'rows': current}}}
        batch = [x for x in games if x[0] == day]
        pending = []
        contexts = {}
        for _, gid, game in batch:
            teams = game.get('teams') or {}
            if len(teams) != 2:
                continue
            for p in game.get('players') or []:
                pid, team = p.get('espn_id'), p.get('team')
                if not pid or team not in teams or p.get('MIN', 0) <= 0:
                    continue
                hist = histories[(season, pid)]
                err = errors[(season, pid)]
                opponents = [t for t in teams if t != team]
                if opponents[0] not in contexts:
                    contexts[opponents[0]] = opponent_context(bundle, opponents[0], date.fromisoformat(day))
                context = contexts[opponents[0]]
                if len(hist) >= 5:
                    rev = list(reversed(hist))
                    log = {'dates': [h['day'] for h in rev], 'season_types': ['Regular Season'] * len(rev),
                           'seasons': [season] * len(rev), 'teams': [h['team'] for h in rev]}
                    for field in FIELDS:
                        log[field] = [h[field] for h in rev]
                    fits = {stat: model.season_fit(log, stat, context, season, team) for stat in STATS}
                    if all(fits.values()) and len(err) >= 8:
                        row = {'day': day, 'gid': gid, 'pid': pid}
                        for window in (10, 20):
                            row[f'sd{window}'] = statistics.stdev(err[-window:])
                        for stat in STATS:
                            mu = fits[stat]['mu']
                            row[stat] = {'y': p[stat], 'mu': mu, 'var': mu + mu * mu / fits[stat]['k'], 'rate': mu / fits[stat]['minutes']}
                        output.append(row)
                    # Base season-rate model's half-life minute forecast (no same-day facts).
                    mins = [h['MIN'] for h in rev]
                    weights = [0.5 ** (i / model.config()['season_rate']['minutes_half_life']) for i in range(len(mins))]
                    forecast = sum(x*w for x, w in zip(mins, weights))/sum(weights)
                    error = p['MIN'] - forecast
                else:
                    error = None
                pending.append((season, pid, {'day': day, 'team': team, **{f: p[f] for f in FIELDS}}, error))
            for team, values in teams.items():
                teamrows.append({'GAME_ID': gid, 'GAME_DATE': day, 'TEAM_ABBREVIATION': team,
                                 '_season': season, **{s: values[s] for s in ('PTS', 'REB', 'AST', 'FG3M')}})
        for season, pid, h, error in pending:
            histories[(season, pid)].append(h)
            if error is not None:
                errors[(season, pid)].append(error)
    return output


def stats(rows, stat, window):
    if not rows:
        return None
    y = np.array([r[stat]['y'] for r in rows], dtype=float)
    mu = np.array([r[stat]['mu'] for r in rows], dtype=float)
    var = np.array([r[stat]['var'] for r in rows], dtype=float)
    e = (y-mu)**2
    days = sorted({r['day'] for r in rows})
    sums = np.array([[e[[r['day'] == d for r in rows]].sum(), var[[r['day'] == d for r in rows]].sum()] for d in days])
    rng = np.random.default_rng(20261222)
    ix = rng.integers(0, len(days), (2000, len(days)))
    draws = sums[ix].sum(axis=1)
    ci = np.quantile(draws[:, 0]/draws[:, 1], [.025, .975])
    return {'n': len(rows), 'actual': float(y.mean()), 'mu': float(mu.mean()), 'mse': float(e.mean()), 'nb_var': float(var.mean()), 'ratio': float(e.sum()/var.sum()), 'ci': ci.tolist()}


def report(rows):
    out = {}
    days = sorted({r['day'] for r in rows})
    dayfold = {d: min(3, i * 4 // len(days)) for i, d in enumerate(days)}
    for window in (20, 10):
        out[str(window)] = {}
        for stat in STATS:
            # Fixed equal-count quantile labels from this descriptive sample; ties split by stable sort.
            ordered = sorted(rows, key=lambda r: (r[f'sd{window}'], r['day'], r['gid'], r['pid']))
            for i, r in enumerate(ordered):
                r['_q'] = min(4, i*5//len(ordered))
            ordered_mu = sorted(rows, key=lambda r: (r[stat]['mu'], r['day'], r['gid'], r['pid']))
            for i, r in enumerate(ordered_mu):
                r['_t'] = min(2, i*3//len(ordered_mu))
            groups = {}
            for label, subset in [('all', rows)] + [(f'fold{i+1}', [r for r in rows if dayfold[r['day']] == i]) for i in range(4)] + [(f'mu{i+1}', [r for r in rows if r['_t'] == i]) for i in range(3)]:
                groups[label] = [stats([r for r in subset if r['_q'] == q], stat, window) for q in range(5)]
            out[str(window)][stat] = groups
    return out



def candidate(rows):
    from scipy.stats import nbinom
    days = sorted({r['day'] for r in rows})
    xx = xy = 0.0
    paired = []
    coefficients = []
    for day in days:
        batch = [r for r in rows if r['day'] == day]
        if xx > 0:
            kappa = max(0.0, xy / xx)
            coefficients.append(kappa)
            for r in batch:
                s = r['PTS']
                mu, var = s['mu'], s['var']
                x = s['rate']**2 * r['sd20']**2
                old_k = mu**2 / (var - mu)
                new_k = mu**2 / (var + kappa*x - mu)
                threshold = max(1, math.ceil(mu))
                old = float(nbinom.sf(threshold-1, old_k, old_k/(old_k+mu)))
                new = float(nbinom.sf(threshold-1, new_k, new_k/(new_k+mu)))
                old, new = np.clip([old, new], 1e-12, 1-1e-12)
                y = int(s['y'] >= threshold)
                loss = lambda p: -(y*math.log(p)+(1-y)*math.log1p(-p))
                paired.append((day, loss(old), loss(new)))
        for r in batch:
            s = r['PTS']
            x = s['rate']**2 * r['sd20']**2
            residual = (s['y']-s['mu'])**2 - s['var']
            xx += x*x
            xy += x*residual
    clusters = defaultdict(list)
    for day, old, new in paired:
        clusters[day].append((old, new))
    sums = np.array([[len(v), sum(x[0] for x in v), sum(x[1] for x in v)] for v in clusters.values()])
    rng = np.random.default_rng(20261222)
    sample = sums[rng.integers(0, len(sums), (2000, len(sums)))].sum(axis=1)
    diff = (sample[:,2]-sample[:,1])/sample[:,0]
    return {'n': len(paired), 'days': len(clusters),
            'old_logloss': float(sums[:,1].sum()/sums[:,0].sum()),
            'new_logloss': float(sums[:,2].sum()/sums[:,0].sum()),
            'delta': float((sums[:,2].sum()-sums[:,1].sum())/sums[:,0].sum()),
            'ci': np.quantile(diff, [.025,.975]).tolist(),
            'last_k': coefficients[-1], 'true_market_lines': 'not collected'}

def main():
    games = load_games()
    rows = rows_for_games(games)
    if not rows:
        raise RuntimeError('no eligible observations')
    result = {'games': len(games), 'rows': len(rows), 'days': len({r['day'] for r in rows}),
              'first_day': min(r['day'] for r in rows), 'last_day': max(r['day'] for r in rows),
              'candidate': candidate(rows), 'results': report(rows)}
    path = Path(__file__).with_name('partial_results.json')
    path.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'results'}, indent=2))


if __name__ == '__main__':
    main()
