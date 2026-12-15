#!/usr/bin/env python3
"""Exploratory dev-only AU draw residual walk-forward; never a deployment gate."""
import collections
import copy
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path('/content/repo') if Path('/content/repo').is_dir() else Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
import au_logloss_ruler as ruler  # noqa: E402

MAJOR = {'randwick', 'rosehill', 'warwick farm', 'canterbury', 'flemington', 'caulfield',
         'moonee valley', 'sandown', 'eagle farm', 'doomben', 'morphettville', 'ascot', 'belmont'}
ARMS = ('curve', 'venue_distance', 'venue_distance_style', 'recent5', 'recent20')


def context(r, row):
    venue = r['venue'].casefold().strip()
    group = venue if venue in MAJOR else 'other_state_unknown'
    match = re.search(r'\d+', str(row.get('distance') or ''))
    dist = int(match.group()) if match else 0
    distance = 'unknown' if not dist else 'sprint' if dist <= 1200 else 'middle' if dist <= 1600 else 'long'
    # These are the engine's already-derived labels, no draw-based imputation.
    style = str(row.get('style') or '').split('/')[0].strip() or '未知'
    q = min(4, (row['barrier'] - 1) * 5 // len(r['rows']))
    rail = r.get('rail') or 'unknown'
    return group, distance, style, q, rail


def key(arm, r, row):
    venue, dist, style, q, rail = context(r, row)
    if arm == 'curve':
        return (q,)
    if arm == 'venue_distance':
        return venue, rail, dist, q
    if arm == 'venue_distance_style':
        return venue, rail, dist, style, q
    return r['venue'].casefold(), rail, q


def probability(r, row, calibration):
    mean = sum(x['ability'] for x in r['rows']) / len(r['rows'])
    n = len(r['rows'])
    z = calibration[0] + calibration[1] * (row['ability'] - mean) + calibration[2] * math.log(3 / (n - 3))
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def build_candidates(races):
    # Baseline predictions for a day are trained strictly on earlier days.
    calibrations = ruler.calibrations(races, 'v2')
    history = {arm: collections.defaultdict(collections.deque) for arm in ARMS}
    byday = collections.defaultdict(list)
    for race in races:
        byday[race['date']].append(race)
    variants = {arm: [] for arm in ARMS}
    baseline = []
    for day in sorted(byday):
        if day not in calibrations:
            # Warm-up data is still used for calibration, but not residuals:
            # it lacks genuinely out-of-sample probabilities.
            for r in byday[day]:
                baseline.append(r)
                for arm in ARMS:
                    variants[arm].append(copy.deepcopy(r))
            continue
        cal = calibrations[day]
        staged = {arm: collections.defaultdict(lambda: [0., 0.]) for arm in ARMS}
        for r in byday[day]:
            baseline.append(r)
            copies = {arm: copy.deepcopy(r) for arm in ARMS}
            for i, row in enumerate(r['rows']):
                p = probability(r, row, cal)
                for arm in ARMS:
                    k = key(arm, r, row)
                    events = history[arm][k]
                    # Recent arm counts actual prior meeting-days, not calendar days.
                    if arm.startswith('recent'):
                        limit = int(arm[6:])
                        vals = list(events)[-limit:]
                    else:
                        vals = events
                    residual = sum(v[0] for v in vals)
                    information = sum(v[1] for v in vals)
                    # Ridge shrinkage, fixed before scoring; changes in ability units.
                    delta_logit = max(-0.5, min(0.5, residual / (information + 20.0)))
                    alpha = max(abs(cal[1]), 0.03)
                    copies[arm]['rows'][i]['ability'] += delta_logit / alpha
                    staged[arm][k][0] += int(row['pos'] <= 3) - p
                    staged[arm][k][1] += p * (1 - p)
            for arm in ARMS:
                variants[arm].append(copies[arm])
        # Never let one race use another result from the same day.
        for arm in ARMS:
            for k, val in staged[arm].items():
                history[arm][k].append(tuple(val))
    return baseline, variants


def bh(results):
    ranked = sorted((v['p_dlogloss_ge0_boot'], k) for k, v in results.items() if v['p_dlogloss_ge0_boot'] is not None)
    adjusted, running = {}, 1.0
    for index in range(len(ranked) - 1, -1, -1):
        p, arm = ranked[index]
        running = min(running, p * len(ranked) / (index + 1))
        adjusted[arm] = running
    return adjusted


def diagnostics(base, variants):
    """Descriptive residual cells and field-size strata; no cell selection."""
    cal = ruler.calibrations(base, 'v2')
    cells = collections.defaultdict(lambda: [0, 0.0])
    strata = collections.defaultdict(lambda: collections.defaultdict(list))
    cals = {arm: ruler.calibrations(races, 'v2') for arm, races in variants.items()}
    for i, race in enumerate(base):
        day = race['date']
        if day not in cal:
            continue
        for row in race['rows']:
            cell = context(race, row)
            cells[cell][0] += 1
            cells[cell][1] += int(row['pos'] <= 3) - probability(race, row, cal[day])
        n = len(race['rows'])
        group = '<=8' if n <= 8 else '9-10' if n <= 10 else '11-12' if n <= 12 else '13+'
        for arm, races in variants.items():
            candidate = races[i]
            b, count = ruler._nll(race, cal[day], version='v2')
            c, _ = ruler._nll(candidate, cals[arm][day], version='v2')
            metrics = np.array(ruler._metrics(candidate)) - np.array(ruler._metrics(race))
            strata[arm][group].append((day, c - b, count, metrics[0], metrics[1]))
    by_cell = [{'venue_group': k[0], 'distance': k[1], 'style': k[2], 'draw_quintile': k[3] + 1,
                'rail': k[4], 'runners': n, 'mean_residual': residual / n}
               for k, (n, residual) in sorted(cells.items()) if n >= 20]
    by_field = {}
    for arm, groups in strata.items():
        by_field[arm] = {}
        for group, rows in groups.items():
            n = sum(x[2] for x in rows)
            by_field[arm][group] = {'races': len(rows), 'days': len({x[0] for x in rows}),
                                    'dlogloss': sum(x[1] for x in rows) / n,
                                    'gold_pp': 100 * sum(x[3] for x in rows) / len(rows),
                                    'good_pp': 100 * sum(x[4] for x in rows) / len(rows)}
    return by_cell, by_field


def main():
    args = [a for a in sys.argv[1:] if a.endswith('.json') and 'kernel' not in a and '/runtime/' not in a and '/jupyter/' not in a]
    inp = Path(args[0]) if len(args) > 0 else Path('/content/dev.json')
    out = Path(args[1]) if len(args) > 1 else Path('/content/au_rail_draw_results.json')
    races = json.loads(inp.read_text())['races']
    if any(not '2026-08-05' <= r['date'] <= '2026-11-23' for r in races):
        raise ValueError('date outside frozen dev')
    races = ruler.eligible(races)
    base, variants = build_candidates(races)
    results = {}
    for arm in ARMS:
        v = ruler.evaluate(base, variants[arm], nnull=0, version='v2')
        # nnull=0 is diagnostic only. No AU gate or promotion claim.
        results[arm] = {k: v[k] for k in ('races', 'days', 'dlogloss', 'gold_pp', 'good_pp', 'auc_delta', 'p_dlogloss_ge0_boot')}
    q = bh(results)
    for arm in results:
        results[arm]['bh_q'] = q.get(arm)
    cells, field_strata = diagnostics(base, variants)
    report = {'purpose': 'exploratory dev only; no model decision', 'results': results,
              'residual_cells_min20_descriptive': cells, 'field_size_strata': field_strata,
              'limitations': ['same-day results lack availability timestamps: not evaluated',
                              'small venues pooled without state/type, which are unverified',
                              'rail may be unknown; unknown is not same rail position',
                              'base replay as-of and final scratch availability need independent audit',
                              'BH is exploratory; full gate including null not run']}
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
