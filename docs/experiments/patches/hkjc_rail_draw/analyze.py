#!/usr/bin/env python3
"""Exploratory dev-only seasonal walk-forward; no deployment verdict."""
import json
import os
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

INPUT = Path(os.environ.get('RAIL_INPUT', '/content/hkjc-rail-draw-dev/dev.csv'))
OUTPUT = Path(os.environ.get('RAIL_OUTPUT', '/content/rail-draw-results.json'))
LAST = '2024-07-31'
CAP = .025
BOOT = int(os.environ.get('RAIL_BOOTSTRAP', '1000'))
SEASON_ONLY = os.environ.get('RAIL_EVAL_SEASON')


def season(day):
    return int(day[:4]) - (int(day[5:7]) < 9)


def bh(p):
    p = np.asarray(p, float)
    order = np.argsort(p)
    adjusted = np.empty(len(p))
    adjusted[order] = np.minimum.accumulate((p[order] * len(p) / np.arange(1, len(p) + 1))[::-1])[::-1]
    return np.minimum(adjusted, 1).tolist()


def calibrate(train, test, target):
    # Scores are not probabilities. Calibration is fit on earlier seasons only.
    m = LogisticRegression(C=10, max_iter=1000)
    m.fit(train[['centered_raw', 'field_log']], train[target])
    return m.predict_proba(test[['centered_raw', 'field_log']])[:, 1]


def cell_effects(train, test, outcome):
    # The parent is venue/surface/rail/distance, child adds draw and style.
    # Both estimates shrink to zero; child shrinks towards the parent.
    parent = ['venue', 'surface', 'rail', 'distance_band']
    child = parent + ['draw', 'style']
    z = train.assign(resid=train[outcome] - train['p_' + outcome])
    pa = z.groupby(parent, dropna=False).resid.agg(['sum', 'count'])
    pc = z.groupby(child, dropna=False).resid.agg(['sum', 'count'])
    # Method-of-moments normal/Bernoulli empirical Bayes. Estimate the
    # between-cell variance from prior-season data only; bound K when sparse.
    noise = float(np.mean(z['p_' + outcome] * (1 - z['p_' + outcome])))
    def strength(tab):
        means = (tab['sum'] / tab['count']).to_numpy()
        between = np.var(means) - np.mean(noise / tab['count'].to_numpy())
        return float(np.clip(noise / max(between, 1e-9), 20, 2000))
    k_parent, k_cell = strength(pa), strength(pc)
    def value(row):
        try:
            a = pa.loc[tuple(row[x] for x in parent)]
            prior = a['sum'] / (a['count'] + k_parent)
        except KeyError:
            prior = 0.
        try:
            a = pc.loc[tuple(row[x] for x in child)]
            return float((a['sum'] + k_cell * prior) / (a['count'] + k_cell))
        except KeyError:
            return float(prior)
    return np.array([value(r) if r.draw > 0 else 0. for _, r in test.iterrows()])


def curve_effects(train, test, outcome):
    # Continuous, field-scaled draw kernel. Rail and venue are never pooled.
    effects = np.zeros(len(test))
    keys = ['venue', 'surface', 'rail']
    train_groups = {k: v for k, v in train[train.draw > 0].groupby(keys, dropna=False)}
    for key, indexes in test.groupby(keys, dropna=False).groups.items():
        v = train_groups.get(key)
        if v is None:
            continue
        pos = test.index.get_indexer(indexes)
        resid = (v[outcome] - v['p_' + outcome]).to_numpy()
        draws = test.loc[indexes, 'scaled_draw'].to_numpy()
        for start in range(0, len(pos), 128):
            weight = np.maximum(0, 1 - np.abs(draws[start:start + 128, None] - v.scaled_draw.to_numpy()[None, :]) / .2)
            effects[pos[start:start + 128]] = (weight @ resid) / (weight.sum(axis=1) + 200)
    effects[test.draw.to_numpy() <= 0] = 0.
    return effects


def draw_within_tier_effects(train, test, outcome):
    """Prior-season per-draw residual relative to its three-tier parent."""
    keys = ['venue', 'surface', 'rail', 'prior_tier']
    valid = train[(train.draw >= 1) & (train.draw <= 14)].copy()
    valid['resid'] = valid[outcome] - valid['p_' + outcome]
    tiers = valid.groupby(keys, dropna=False).resid.agg(['sum', 'count'])
    draws = valid.groupby(keys + ['draw'], dropna=False).resid.agg(['sum', 'count'])
    effects = []
    for row in test.itertuples():
        if not 1 <= row.draw <= 14:
            effects.append(0.)
            continue
        key = tuple(getattr(row, k) for k in keys)
        try:
            parent, child = tiers.loc[key], draws.loc[key + (row.draw,)]
            # Compare two separately shrunk estimates, avoiding an apparent
            # draw effect merely because its tier has an overall residual.
            effects.append(float(child['sum'] / (child['count'] + 200)
                                 - parent['sum'] / (parent['count'] + 200)))
        except KeyError:
            effects.append(0.)
    return np.asarray(effects)


def summarize(values, days, rng):
    d = pd.DataFrame({'day': days, 'value': values}).groupby('day').value.agg(['sum', 'count']).to_numpy()
    samples = rng.integers(0, len(d), size=(BOOT, len(d)))
    draw = d[samples]
    bs = draw[:, :, 0].sum(axis=1) / draw[:, :, 1].sum(axis=1)
    return {'estimate': float(np.mean(values)), 'ci95': np.quantile(bs, [.025, .975]).tolist(),
            'p_two_sided_bootstrap': float(min(1., 2 * min((1 + np.sum(bs <= 0)) / (BOOT + 1), (1 + np.sum(bs >= 0)) / (BOOT + 1))))}


def rolling_asof(now):
    hist = defaultdict(list)
    prior_days = []
    for day, inds in now.groupby('date', sort=True).groups.items():
        batch = now.loc[inds]
        for i, row in batch.iterrows():
            key = (row.venue, row.surface, row.rail, row.band)
            for target in ('win', 'place'):
                obs = hist[(key, target)]
                for n in ('1', '4', 'season'):
                    days = set(prior_days[-int(n):]) if n != 'season' else None
                    subset = [x for x in obs if days is None or x[0] in days]
                    if subset:
                        now.loc[i, 'rolling_' + n + '_' + target] = sum(x[1] for x in subset) / (sum(x[2] for x in subset) + 40)
        for key, group in batch.groupby(['venue', 'surface', 'rail', 'band'], dropna=False):
            for target in ('win', 'place'):
                hist[(key, target)].append((day, (group[target] - group['p_' + target]).sum(), len(group)))
        prior_days.append(day)
    return now


def correlation_by_day(x, y, days, rng):
    valid = np.isfinite(x) & np.isfinite(y) & (x != 0)
    x, y, days = x[valid], y[valid], days[valid]
    frame = pd.DataFrame({'day': days, 'x': x, 'y': y, 'xx': x*x, 'yy': y*y, 'xy': x*y, 'n': 1})
    grouped = frame.groupby('day').sum().to_numpy()
    def corr(a):
        sx, sy, sxx, syy, sxy, n = np.moveaxis(a, -1, 0)
        denominator = np.sqrt(np.maximum((sxx-sx*sx/n) * (syy-sy*sy/n), 0))
        return np.divide(sxy-sx*sy/n, denominator, out=np.zeros_like(denominator), where=denominator > 0)
    if len(grouped) < 2:
        return {'runners_nonzero_signal': int(valid.sum()), 'estimate': None, 'ci95': None, 'p_two_sided_bootstrap': None}
    draws = rng.integers(0, len(grouped), size=(BOOT, len(grouped)))
    bootstrap = corr(grouped[draws].sum(axis=1))
    return {'runners_nonzero_signal': int(valid.sum()), 'estimate': float(corr(grouped.sum(axis=0))),
            'ci95': np.quantile(bootstrap, [.025, .975]).tolist(),
            'p_two_sided_bootstrap': float(min(1., 2 * min((1 + np.sum(bootstrap <= 0)) / (BOOT + 1), (1 + np.sum(bootstrap >= 0)) / (BOOT + 1))))}


def main():
    df = pd.read_csv(INPUT, dtype={'date': str, 'rail': str, 'style': str})
    if df.empty or (df.date > LAST).any() or (df.date < '2020-09-01').any():
        raise ValueError('Input must be nonempty and entirely within the dev window')
    # Explicit non-starters are removed before ranking; known non-finishers
    # remain runners and are treated as outside the placings.
    df = df[~df.result_status.fillna('').str.upper().str.startswith(('WX', 'WV'))].copy()
    known_nonfinish = {'PU', 'UR', 'FE', 'DNF', 'TNP', 'DISQ'}
    unknown = df.pos.isna() & ~df.result_status.fillna('').isin(known_nonfinish)
    if unknown.any():
        raise ValueError('Unrecognised missing results; refusing to infer placings')
    df.loc[df.pos.isna(), 'pos'] = 999
    df = df.sort_values(['date', 'race', 'horse_no']).reset_index(drop=True)
    df['field'] = df.groupby(['date', 'race']).horse_no.transform('size')
    df['rank'] = df.groupby(['date', 'race']).raw.rank(method='first', ascending=False)
    df['season'] = df.date.map(season)
    if SEASON_ONLY:
        df = df[df.season <= int(SEASON_ONLY)].copy().reset_index(drop=True)
    df['distance_band'] = np.where(df.distance <= 1200, 'short', 'long')
    df['draw'] = df.draw.fillna(0).astype(int)
    df['style'] = df['style'].fillna('U')
    df['scaled_draw'] = np.where(df.draw > 0, (df.draw - 1) / np.maximum(df.field - 1, 1), .5)
    df['band'] = np.where(df.draw <= 4, 'I', np.where(df.draw <= 8, 'M', 'O'))
    df.loc[df.draw <= 0, 'band'] = 'unknown'
    straight = (df.venue.isin(['沙田', 'ST', 'ShaTin'])) & (df.surface == 'turf') & (df.distance == 1000)
    df['prior_tier'] = np.where(df.draw <= 4, '1-4',
                                np.where(straight, np.where(df.draw <= 7, '5-7', '8+'),
                                         np.where(df.draw <= 8, '5-8', '9+')))
    df['centered_raw'] = df.raw - df.groupby(['date', 'race']).raw.transform('mean')
    df['field_log'] = np.log(np.maximum(df.field - 3, 1) / 3)
    df['win'] = (df.pos == 1).astype(int)
    df['place'] = (df.pos <= 3).astype(int)
    pieces = []
    for s in sorted(df.season.unique()):
        train = df[df.season < s]
        now = df[df.season == s].copy().reset_index(drop=True)
        if train.empty:
            continue
        for target in ('win', 'place'):
            now['p_' + target] = calibrate(train, now, target)
        previous = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()
        for target in ('win', 'place'):
            now['cell_' + target] = 0.
            now['curve_' + target] = 0.
            now['draw_tier_' + target] = 0.
            if not previous.empty:
                now['cell_' + target] = cell_effects(previous, now, target)
                now['curve_' + target] = curve_effects(previous, now, target)
                now['draw_tier_' + target] = draw_within_tier_effects(previous, now, target)
            for n in ('1', '4', 'season'):
                now['rolling_' + n + '_' + target] = 0.
        # Same-day outcomes become visible only after every race on that date.
        now = rolling_asof(now)
        pieces.append(now)
    data = pd.concat(pieces, ignore_index=True)
    if SEASON_ONLY:
        data = data[data.season == int(SEASON_ONLY)].copy()
    if data.empty:
        raise ValueError('No evaluated seasons; need at least two seasons')

    # Fixed, deliberately conservative additive probability shifts; caps avoid
    # unbounded small-cell changes. No tuning on the evaluated seasons.
    arms = {'interaction': 'cell', 'continuous': 'curve', 'draw_vs_tier': 'draw_tier', 'last1': 'rolling_1',
            'last4': 'rolling_4', 'season': 'rolling_season'}
    rng = np.random.default_rng(20261215)
    result = {'scope': 'exploratory dev only; baseline replay fidelity unverified', 'races': int(data.groupby(['date', 'race']).ngroups),
              'seasons': sorted(int(x) for x in data.season.unique()), 'arms': {}, 'venues': {}, 'bootstrap_replicates': BOOT, 'autocorrelation': {}}
    tests = []
    def evaluate(subset, destination):
        for arm, feature in arms.items():
            record = {}
            predicted = {}
            for target in ('win', 'place'):
                baseline = np.clip(subset['p_' + target].to_numpy(), 1e-5, 1 - 1e-5)
                y = subset[target].to_numpy()
                candidate = np.clip(baseline + np.clip(subset[feature + '_' + target].to_numpy(), -CAP, CAP), 1e-5, 1 - 1e-5)
                predicted[target] = candidate
                loss = lambda p: -(y * np.log(p) + (1 - y) * np.log1p(-p))
                record['delta_logloss_' + target] = summarize(loss(candidate) - loss(baseline), subset.date.to_numpy(), rng)
                tests.append((record['delta_logloss_' + target], 'p_two_sided_bootstrap'))
            tmp = subset[['date', 'race', 'rank', 'pos']].copy()
            tmp['candidate_p'] = predicted['place']
            tmp['candidate_rank'] = tmp.groupby(['date', 'race']).candidate_p.rank(method='first', ascending=False)
            tmp['base_hit'] = (tmp['rank'] <= 2) & (tmp.pos <= 3)
            tmp['candidate_hit'] = (tmp.candidate_rank <= 2) & (tmp.pos <= 3)
            race = tmp.groupby(['date', 'race'])[['base_hit', 'candidate_hit']].max().reset_index()
            record['delta_top2_any_place'] = summarize((race.candidate_hit.astype(int) - race.base_hit.astype(int)).to_numpy(), race.date.to_numpy(), rng)
            tests.append((record['delta_top2_any_place'], 'p_two_sided_bootstrap'))
            destination[arm] = record
    evaluate(data, result['arms'])
    for venue, subset in data.groupby('venue', sort=True):
        result['venues'][str(venue)] = {'races': int(subset.groupby(['date', 'race']).ngroups), 'arms': {}}
        evaluate(subset, result['venues'][str(venue)]['arms'])
    # Prediction association, not same-day in-play bias. Each day's outcome is
    # paired with a signal formed strictly before the day.
    for n in ('1', '4', 'season'):
        column = 'rolling_' + n + '_place'
        x = data[column].to_numpy()
        y = (data.place - data.p_place).to_numpy()
        record = correlation_by_day(x, y, data.date.to_numpy(), rng)
        result['autocorrelation'][n] = record
        if record['p_two_sided_bootstrap'] is not None:
            tests.append((record, 'p_two_sided_bootstrap'))
    for entry, q in zip((x[0] for x in tests), bh([x[0][x[1]] for x in tests])):
        entry['bh_q_family'] = q
    result['bh_family_size'] = len(tests)
    # Diagnostics only: empirical-Bayes values are computed from earlier seasons.
    cell = data.groupby(['season', 'venue', 'surface', 'rail', 'distance_band', 'draw', 'style'], dropna=False).agg(
        n=('place', 'size'), observed=('place', 'mean'), predicted=('p_place', 'mean'), eb_prior=('cell_place', 'mean')).reset_index()
    cell.to_csv(OUTPUT.with_name('rail-draw-cells.csv'), index=False)
    result['cell_csv'] = 'rail-draw-cells.csv'
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
