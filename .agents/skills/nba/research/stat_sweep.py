#!/usr/bin/env python3
"""Dev-only NBA boxscore diagnostic. Pack locally; analyze the packed files on Colab.

No model changes. Dates in the ledger are Sydney analysis dates; ESPN dates are
US Eastern. A leg matches a unique player/team/game on its recorded Eastern tip date.
CPU dependencies: pandas, numpy, scipy, pyarrow (pack only).
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import hashlib
import json
import math
from pathlib import Path
import re

try:
    import numpy as np
    import pandas as pd
    from scipy.optimize import minimize
    from scipy.special import logit
    from scipy.stats import rankdata, t as student_t
except ImportError:
    # Packing only needs pyarrow; analysis needs the full scientific stack.
    np = pd = None

DEV_START = '2026-10-16'
DEV_END = '2026-12-07'
EXCLUDED_DAYS = frozenset({'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'})
MARKETS = {'pts', 'reb', 'ast', 'fg3m'}
BASIC = ['pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'tov', 'fouls',
         'minutes', 'fga', 'fta', 'fg3a', 'plus_minus', 'fgm', 'ftm']
ALIASES = {'GS': 'GSW', 'NO': 'NOP', 'NY': 'NYK', 'SA': 'SAS', 'UTAH': 'UTA', 'WSH': 'WAS'}
BOX_FIELDS = ['game_date', 'event_id', 'season', 'team', 'opponent', 'home_away',
              'player_name', 'player_id', 'position', 'starter', 'team_score', 'opp_score', *BASIC]
LEDGER_FIELDS = ['target_date', 'game_tag', 'player', 'team', 'market', 'line', 'side',
                 'p_final', 'y', 'actual', 'tip_off']


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('missing or invalid date')
    return date.fromisoformat(value)


def aware(v):
    dt = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('naive timestamp')
    return dt


def eastern_tip(v):
    try:
        return aware(v).astimezone(ZoneInfo('America/New_York')).date()
    except (ValueError, TypeError):
        raise ValueError('missing or invalid tip_off')


def safe_team(v):
    s = str(v or '').strip().upper()
    return ALIASES.get(s, s)


def name_key(v):
    return re.sub(r'[^a-z0-9]+', '', str(v or '').lower())


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def leg_key(r):
    try:
        return (r['target_date'], r['game_tag'], r['player'], r['market'],
                float(r['line']), r.get('side') or 'over')
    except (KeyError, TypeError, ValueError):
        return None


def pack_ledger(ledger_dir, output):
    """Open only dev-date files and validate EVERY row's own date before use."""
    counts = Counter()
    with Path(output).open('w', encoding='utf-8') as out:
        for path in sorted(Path(ledger_dir).glob('*.jsonl')):
            try:
                fileday = day(path.stem)
            except ValueError:
                counts['invalid_filename'] += 1
                continue
            if fileday.isoformat() in EXCLUDED_DAYS:
                counts['excluded_file_not_opened'] += 1
                continue
            if fileday < day(DEV_START):
                counts['earlier_file_not_opened'] += 1
                continue
            if fileday > day(DEV_END):
                counts['later_file_not_opened'] += 1
                continue
            rows = []
            with path.open(encoding='utf-8') as src:
                for line in src:
                    try:
                        row = json.loads(line)
                        if not isinstance(row, dict) or day(row.get('target_date')) != fileday:
                            raise ValueError('date mismatch')
                    except (ValueError, TypeError, json.JSONDecodeError):
                        counts['invalid_or_mismatched_row'] += 1
                        continue
                    counts['dev_rows_checked'] += 1
                    rows.append(row)
            exclusions = {(r['target_date'], r.get('game_tag')) for r in rows if r.get('row_type') == 'no_prediction'}
            settlements = {}
            candidates = {}
            for r in rows:
                k = leg_key(r)
                if k is None:
                    continue
                if (r['target_date'], None) in exclusions or (r['target_date'], r.get('game_tag')) in exclusions:
                    continue
                if r.get('row_type') == 'settlement':
                    settlements.setdefault(k, r)
                elif r.get('row_type') in ('model_obs', 'ou_model_obs'):
                    if any(r.get(flag) is not False for flag in ('post_tip', 'late_write', 'tip_unknown')):
                        continue
                    if r.get('snapshot_role') not in ('production', 'final_refresh'):
                        continue
                    if not r.get('snapshot_id') or not r.get('snapshot_created_at'):
                        continue
                    try:
                        if eastern_tip(r.get('tip_off')) > day(DEV_END) or eastern_tip(r.get('tip_off')).isoformat() in EXCLUDED_DAYS:
                            continue
                        tip = aware(r['tip_off'])
                        if any(aware(r[field]) >= tip for field in ('snapshot_created_at', 'odds_captured_at', 'recorded_at')):
                            continue
                    except (ValueError, KeyError, TypeError):
                        continue
                    candidates.setdefault(k, []).append(r)
            for k, choices in candidates.items():
                result = settlements.get(k)
                if not result or result.get('outcome') not in ('hit', 'miss') or result.get('y') not in (0, 1):
                    continue
                r = choices[max((x['snapshot_created_at'], x.get('snapshot_role') == 'final_refresh', x['snapshot_id'], i) for i, x in enumerate(choices))[3]]
                try:
                    p, actual = float(r['p_final']), float(result['actual'])
                    if not 0 < p < 1 or not math.isfinite(actual) or not math.isfinite(k[4]):
                        continue
                except (ValueError, TypeError, KeyError):
                    continue
                if r.get('market') not in MARKETS or k[5] not in ('over', 'under') or actual == k[4]:
                    continue
                expected = int(actual > k[4]) if k[5] == 'over' else int(actual < k[4])
                if expected != result['y']:
                    counts['inconsistent_settlement'] += 1
                    continue
                packed = {field: r.get(field) for field in LEDGER_FIELDS}
                packed.update(side=k[5], p_final=p, y=expected, actual=actual)
                out.write(json.dumps(packed, allow_nan=False) + '\n')
                counts['legs'] += 1
    return dict(counts)


def pack_box(source, output):
    # Filter on the parquet column in Arrow; never read post-dev rows into Python.
    import pyarrow.dataset as ds
    dataset = ds.dataset(source, format='parquet')
    typ = dataset.schema.field('game_date').type
    import pyarrow as pa
    cutoff = day(DEV_END) if pa.types.is_date(typ) else DEV_END
    table = dataset.to_table(columns=[c for c in BOX_FIELDS if c in dataset.schema.names],
                             filter=(ds.field('game_date') <= cutoff) & ~ds.field('game_date').isin([day(d) if pa.types.is_date(typ) else d for d in EXCLUDED_DAYS]))
    dates = table.column('game_date').to_pylist()
    if not dates:
        raise ValueError('no dev boxscore rows')
    for value in dates:
        if day(str(value)[:10]) > day(DEV_END) or str(value)[:10] in EXCLUDED_DAYS:
            raise ValueError('post-dev boxscore leaked through filter')
    import pyarrow.csv as csv
    csv.write_csv(table, str(output))
    return {'rows': len(dates), 'max_game_date': str(max(dates))[:10]}



def pack(args):
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    legs, box = out / 'dev_legs.jsonl', out / 'dev_box.csv'
    counts = pack_ledger(args.ledger_dir, legs)
    box_info = pack_box(args.boxscore, box)
    if not counts.get('legs'):
        raise ValueError('no eligible settled pre-tip dev legs')
    manifest = {'dev_start': DEV_START, 'dev_end': DEV_END, 'excluded_days': sorted(EXCLUDED_DAYS), 'legs': counts, 'box': box_info,
                'files': {p.name: {'sha256': sha(p), 'bytes': p.stat().st_size} for p in (legs, box)}}
    (out / 'pack_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(manifest, indent=2))


def bh(pvalues):
    p = np.asarray(pvalues, dtype=float)
    q = np.full(len(p), np.nan)
    ids = np.flatnonzero(np.isfinite(p))
    if len(ids):
        order = ids[np.argsort(p[ids])]
        vals = p[order] * len(order) / np.arange(1, len(order) + 1)
        q[order] = np.minimum(1, np.minimum.accumulate(vals[::-1])[::-1])
    return q


def add_raw_features(box):
    box = box.copy()
    for c in BASIC + ['team_score', 'opp_score']:
        if c not in box:
            box[c] = np.nan
        box[c] = pd.to_numeric(box[c], errors='coerce')
    for c in ('team', 'opponent'):
        box[c] = box[c].map(safe_team)
    for c in ('player_name', 'season', 'position', 'home_away'):
        box[c] = box[c].fillna('').astype(str)
    box['name_key'] = box.player_name.map(name_key)
    box['player_id'] = box.player_id.fillna('').astype(str).str.strip()
    box['starter'] = box.starter.map(lambda x: 1.0 if str(x).lower() in ('true', '1', '1.0') else 0.0 if str(x).lower() in ('false', '0', '0.0') else np.nan)
    sums = box.groupby(['event_id', 'team'])[BASIC].sum(min_count=1).add_prefix('team_')
    box = box.join(sums, on=['event_id', 'team'])
    safe = lambda s: s.where(s > 0)
    box['ts_pct'] = box.pts / safe(2 * (box.fga + .44 * box.fta))
    box['efg_pct'] = (box.fgm + .5 * box.fg3m) / safe(box.fga)
    # Explicit proxies: offensive rebounds and on-court team totals are absent.
    box['poss_proxy'] = box.team_fga + .44 * box.team_fta + box.team_tov
    box['usage_proxy_pct'] = 100 * (box.fga + .44 * box.fta + box.tov) * box.team_minutes / safe(box.minutes * 5 * box.poss_proxy)
    box['assist_share_proxy_pct'] = 100 * box.ast / safe(box.team_ast)
    box['rebound_share_proxy_pct'] = 100 * box.reb / safe(box.team_reb)
    box['team_ortg_proxy'] = 100 * box.team_score / safe(box.poss_proxy)
    box['team_drtg_proxy'] = 100 * box.opp_score / safe(box.poss_proxy)
    box['pace_proxy_48'] = 5 * 48 * box.poss_proxy / safe(box.team_minutes)
    for c in BASIC:
        box[c + '_per36'] = 36 * box[c] / safe(box.minutes)
        box[c + '_per100_team_poss_proxy'] = 100 * box[c] * box.team_minutes / safe(box.minutes * 5 * box.poss_proxy)
    return box


def features_for(leg, target, hist, allbox):
    d = target['game_date']
    hist = hist[hist.game_date < d].sort_values(['game_date', 'event_id'])
    features = {}
    audit = {}
    def put(key, value, source):
        try:
            val = float(value)
        except (TypeError, ValueError):
            return
        if math.isfinite(val):
            if source is not None and source >= d:
                raise AssertionError('same-day/future source for ' + key)
            features[key] = val
            audit[key] = source
    cols = BASIC + ['ts_pct', 'efg_pct', 'usage_proxy_pct', 'assist_share_proxy_pct', 'rebound_share_proxy_pct', 'starter', 'pace_proxy_48', 'team_ortg_proxy', 'team_drtg_proxy'] + [c + suffix for c in BASIC for suffix in ('_per36', '_per100_team_poss_proxy')]
    season = hist[hist.season == target['season']]
    for col in cols:
        for label, subset in [('l3', hist.tail(3)), ('l5', hist.tail(5)), ('l10', hist.tail(10)), ('season', season)]:
            vals = subset.dropna(subset=[col])
            if len(vals):
                put(f'{col}_{label}', vals[col].mean(), vals.game_date.max())
        vals = hist.dropna(subset=[col])
        if len(vals):
            put(f'{col}_ewma5', vals[col].ewm(span=5, adjust=False).mean().iloc[-1], vals.game_date.max())
        vals = hist.tail(10).dropna(subset=[col])
        if len(vals) >= 3:
            put(f'{col}_trend_l10', np.polyfit(np.arange(len(vals)), vals[col].to_numpy(float), 1)[0], vals.game_date.max())
    if len(hist):
        latest = hist.game_date.max()
        last = hist.iloc[-1]
        gap = (day(d) - day(latest)).days
        put('rest_days', gap - 1, latest)
        put('back_to_back', gap == 1, latest)
        put('games_last_7_days', sum(day(d) - day(x) <= timedelta(days=7) for x in hist.game_date), latest)
        put('games_last_14_days', sum(day(d) - day(x) <= timedelta(days=14) for x in hist.game_date), latest)
        put('previous_starter', last.starter, latest)
        put('minutes_std_l10', hist.tail(10).minutes.std(), latest)
        against = hist[hist.opponent == target['opponent']]
        for c in BASIC:
            valid = against.dropna(subset=[c])
            if len(valid):
                put(c + '_vs_opponent', valid[c].mean(), valid.game_date.max())
        # Venue is scheduled context; no contemporaneous game outcome used.
        if target['home_away'] in ('home', 'away'):
            put('home_game', target['home_away'] == 'home', None)
        # Team/opponent ratings: only older team games, unique game rows.
        for label, team in [('team', target['team']), ('opponent', target['opponent'])]:
            th = allbox[(allbox.team == team) & (allbox.game_date < d)].drop_duplicates('event_id').sort_values('game_date').tail(10)
            for c in ('team_ortg_proxy', 'team_drtg_proxy', 'pace_proxy_48'):
                valid = th.dropna(subset=[c])
                if len(valid):
                    put(f'{label}_{c}_l10', valid[c].mean(), valid.game_date.max())
        pos = last.position
        if pos:
            # Current position is not used: last known position only.
            allowed = allbox[(allbox.opponent == target['opponent']) & (allbox.position == pos) & (allbox.game_date < d)]
            if len(allowed):
                grouped = allowed.groupby(['game_date', 'event_id'], as_index=False).pts.sum(min_count=1).sort_values('game_date').tail(10).dropna(subset=['pts'])
                if len(grouped):
                    put('opponent_position_points_allowed_l10', grouped.pts.mean(), grouped.game_date.max())
    return features, audit


def build_dataset(legs, box):
    box = add_raw_features(box)
    box['event_id'] = box.event_id.astype(str)
    if box.duplicated(['event_id', 'team', 'name_key']).any():
        raise ValueError('ambiguous player identity within a game')
    indexes = {(name, team): g for (name, team), g in box.groupby(['name_key', 'team'])}
    allplayers = {name: g for name, g in box.groupby('name_key')}
    allids = {ident: g for ident, g in box[box.player_id != ''].groupby('player_id')}
    records, audits = [], []
    stats = Counter()
    cache = {}
    for leg in legs:
        stats['legs'] += 1
        try:
            td = day(leg['target_date'])
            if not day(DEV_START) <= td <= day(DEV_END) or td.isoformat() in EXCLUDED_DAYS:
                raise ValueError('post-dev leg')
        except (KeyError, ValueError):
            raise ValueError('invalid or post-dev leg')
        team, name = safe_team(leg.get('team')), name_key(leg.get('player'))
        if not name or not team:
            stats['missing_identity'] += 1
            continue
        candidates = indexes.get((name, team))
        if candidates is None:
            stats['no_player_team_match'] += 1
            continue
        game_tag = {safe_team(x) for x in str(leg.get('game_tag') or '').split('_')}
        try:
            tip_day = eastern_tip(leg.get('tip_off')).isoformat()
        except ValueError:
            stats['missing_tip_time'] += 1
            continue
        if tip_day > DEV_END or tip_day in EXCLUDED_DAYS:
            raise ValueError('post-dev game')
        possible = candidates[(candidates.game_date == tip_day) & candidates.opponent.isin(game_tag) & candidates.team.isin(game_tag)]
        if len(possible) != 1:
            stats['ambiguous_or_missing_game'] += 1
            continue
        target = possible.iloc[0]
        try:
            actual = float(leg['actual'])
            box_actual = float(target[leg['market']])
        except (KeyError, TypeError, ValueError):
            stats['missing_box_outcome'] += 1
            continue
        if not math.isfinite(box_actual) or not math.isclose(actual, box_actual, abs_tol=1e-6):
            stats['settlement_box_disagreement'] += 1
            continue
        ident = target.player_id
        same_name_ids = set(allplayers[name].player_id) - {''}
        if not ident and len(same_name_ids) > 1:
            stats['ambiguous_player_history'] += 1
            continue
        hist = allids[ident] if ident else allplayers[name]
        ck = (target.event_id, team, name)
        if ck not in cache:
            cache[ck] = features_for(leg, target, hist, box)
        feats, audit = cache[ck]
        records.append({**leg, 'game_date': target.game_date, 'event_id': target.event_id, **feats})
        audits.append({'game_date': target.game_date, **audit})
        stats['matched'] += 1
    return pd.DataFrame(records), audits, dict(stats)


def model_fit(x, p, y):
    # Fixed logit(p_final) offset: coefficient tests only incremental information.
    z = (x - np.mean(x)) / np.std(x)
    offset = logit(np.clip(p, 1e-6, 1 - 1e-6))
    def loss(b):
        t = offset + b[0] + b[1] * z
        return np.mean(np.logaddexp(0, t) - y * t) + 1e-6 * np.dot(b, b)
    opt = minimize(loss, np.zeros(2), method='BFGS')
    return opt.x, float(np.mean(x)), float(np.std(x))


def evaluate(group, feature, bootstrap, seed):
    frame = group[list(dict.fromkeys(['game_date', 'event_id', 'p_final', 'y', 'actual', 'line', feature]))].dropna().copy()
    n = len(frame)
    result = {'n': n, 'coverage': n / len(group) if len(group) else 0}
    if n < 30 or frame.game_date.nunique() < 4 or frame[feature].nunique() < 2 or frame.y.nunique() < 2:
        return result
    x, p, y = (frame[c].to_numpy(float) for c in (feature, 'p_final', 'y'))
    days = frame.game_date.to_numpy()
    residual = y - p
    ranks = rankdata(x)
    def corr(a, b):
        return float(np.corrcoef(rankdata(a), rankdata(b))[0, 1]) if np.std(a) and np.std(b) else np.nan
    result['spearman_model_residual'] = corr(x, residual)
    result['spearman_line_residual'] = corr(x, frame.actual.to_numpy(float) - frame.line.to_numpy(float))
    result['spearman_hit'] = corr(x, y)
    # Expanding-day out-of-sample predictions; first two days are training only.
    improvement = np.full(n, np.nan)
    calibration = np.full(n, np.nan)
    for testday in sorted(set(days))[2:]:
        train, test = days < testday, days == testday
        if train.sum() < 20 or np.std(x[train]) == 0 or len(set(y[train])) < 2:
            continue
        coef, mean, scale = model_fit(x[train], p[train], y[train])
        base = logit(np.clip(p[test], 1e-6, 1 - 1e-6))
        train_offset = logit(np.clip(p[train], 1e-6, 1 - 1e-6))
        cal = minimize(lambda b: np.mean(np.logaddexp(0, train_offset + b[0]) - y[train] * (train_offset + b[0])) + 1e-6 * b[0] ** 2, [0.0], method='BFGS').x[0]
        baseline = base + cal
        new = base + coef[0] + coef[1] * (x[test] - mean) / scale
        raw_loss = np.logaddexp(0, base) - y[test] * base
        base_loss = np.logaddexp(0, baseline) - y[test] * baseline
        calibration[test] = raw_loss - base_loss
        improvement[test] = base_loss - (np.logaddexp(0, new) - y[test] * new)
    valid = np.isfinite(improvement)
    unique_days = np.unique(days[valid])
    result['oos_n'] = int(valid.sum())
    result['oos_days'] = len(unique_days)
    if len(unique_days) < 2:
        return result
    result['logloss_improvement'] = float(improvement[valid].mean())
    result['calibration_baseline_improvement'] = float(calibration[valid].mean())
    result['oos_games'] = int(frame.loc[valid, 'event_id'].nunique()) if 'event_id' in frame else None
    # Game-day cluster bootstrap, weighted by the number of observations per day.
    # Spearman CI holds the original ranks fixed when reweighting clusters.
    rng = np.random.default_rng(seed)
    groups = [np.flatnonzero(days == d) for d in unique_days]
    sample = rng.integers(0, len(groups), (bootstrap, len(groups)))
    counts = np.array([np.bincount(row, minlength=len(groups)) for row in sample])
    sizes = np.array([len(idx) for idx in groups], dtype=float)
    totals = np.array([improvement[idx].sum() for idx in groups])
    delta = (counts @ totals) / (counts @ sizes)
    result['logloss_ci_low'], result['logloss_ci_high'] = map(float, np.quantile(delta, [.025, .975]))
    # Fixed ranks, recomputed weighted covariance in each cluster resample.
    valid_idx = np.flatnonzero(valid)
    xr, rr = np.empty(n), np.empty(n)
    xr[valid_idx], rr[valid_idx] = rankdata(x[valid]), rankdata(residual[valid])
    moments = np.array([[len(idx), xr[idx].sum(), rr[idx].sum(),
                         (xr[idx] ** 2).sum(), (rr[idx] ** 2).sum(),
                         (xr[idx] * rr[idx]).sum()] for idx in groups])
    m = counts @ moments
    with np.errstate(divide='ignore', invalid='ignore'):
        covariance = m[:, 5] - m[:, 1] * m[:, 2] / m[:, 0]
        vx = m[:, 3] - m[:, 1] ** 2 / m[:, 0]
        vy = m[:, 4] - m[:, 2] ** 2 / m[:, 0]
        rho = covariance / np.sqrt(np.maximum(vx, 0) * np.maximum(vy, 0))
    finite_rho = rho[np.isfinite(rho)]
    if len(finite_rho):
        result['spearman_ci_low'], result['spearman_ci_high'] = map(float, np.quantile(finite_rho, [.025, .975]))
    # Cluster-robust t test, not the resolution-limited bootstrap sign count.
    # Few independent days make this approximation fragile and exploratory.
    mean = result['logloss_improvement']
    centered = totals - mean * sizes
    se = np.sqrt(len(groups) / (len(groups) - 1) * np.sum(centered ** 2)) / sizes.sum()
    if se > 0:
        result['p_value'] = float(2 * student_t.sf(abs(mean / se), df=len(groups) - 1))

    return result


def analyze(args):
    if pd is None or np is None:
        raise RuntimeError('analysis requires numpy, pandas and scipy')
    root = Path(args.input_dir)
    manifest = json.loads((root / 'pack_manifest.json').read_text())
    if manifest.get('dev_end') != DEV_END or manifest.get('excluded_days') != sorted(EXCLUDED_DAYS):
        raise ValueError('unexpected dev cutoff')
    for filename in ('dev_legs.jsonl', 'dev_box.csv'):
        if sha(root / filename) != manifest['files'][filename]['sha256']:
            raise ValueError('packed SHA mismatch: ' + filename)
    legs = []
    for line in (root / 'dev_legs.jsonl').open():
        r = json.loads(line)
        if not day(DEV_START) <= day(r['target_date']) <= day(DEV_END) or r['target_date'] in EXCLUDED_DAYS or eastern_tip(r['tip_off']).isoformat() in EXCLUDED_DAYS:
            raise ValueError('post-dev ledger row')
        legs.append(r)
    box = pd.read_csv(root / 'dev_box.csv', dtype={'event_id': str, 'player_id': str})
    if any(day(str(x)) > day(DEV_END) or str(x) in EXCLUDED_DAYS for x in box.game_date):
        raise ValueError('post-dev boxscore row')
    data, audits, stats = build_dataset(legs, box)
    if data.empty:
        raise ValueError('no uniquely matched legs')
    features = sorted(set().union(*(set(a) - {'game_date'} for a in audits)))
    results = []
    for (market, side), group in data.groupby(['market', 'side']):
        for feature in features:
            row = {'stat': feature, 'market': market, 'side': side, 'group_n': len(group)}
            if feature in group:
                row.update(evaluate(group, feature, args.bootstrap, args.seed))
            results.append(row)
    ranking = pd.DataFrame(results)
    for column in ('p_value', 'logloss_improvement'):
        if column not in ranking:
            ranking[column] = np.nan
    ranking['q_value'] = bh(ranking.get('p_value', pd.Series(np.nan, index=ranking.index)))
    ranking.sort_values(['q_value', 'logloss_improvement'], ascending=[True, False], na_position='last', inplace=True)
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    ranking.to_csv(output / 'ranking.csv', index=False)
    checks = []
    for feature in features:
        sources = [(a['game_date'], a.get(feature)) for a in audits if feature in a]
        bad = sum(src is not None and src >= target for target, src in sources)
        checks.append({'stat': feature, 'rows': len(sources), 'violations': bad, 'latest_source': max((src for _, src in sources if src is not None), default=None), 'scheduled_context_only': all(src is None for _, src in sources)})
    (output / 'asof_audit.json').write_text(json.dumps(checks, indent=2) + '\n')
    summary = {'dev_end': DEV_END, 'pack_sha256': sha(root / 'pack_manifest.json'), 'counts': stats,
               'hypotheses': len(ranking), 'tested': int(ranking.p_value.notna().sum()) if 'p_value' in ranking else 0,
               'bootstrap_replicates': args.bootstrap, 'seed': args.seed, 'q_lt_005': int((ranking.q_value < .05).sum()), 'q_lt_010': int((ranking.q_value < .10).sum()), 'top_20': json.loads(ranking.head(20).to_json(orient='records')),
               'notes': ['diagnostic only; no model changes', 'multiple lines per player/game are dependent; bootstrap is by game day',
                         'fixed p_final offset; expanding-day calibration baseline versus calibration plus stat, paired log-loss',
                         'usage, rebound, assist, possession, pace and ratings are named proxies, not official metrics',
                         'offensive rebounds and on-court totals absent; rates and pace approximate',
                         'opponent-position points use last known position and historical full-game boxscore',
                         'game matching requires a played boxscore row; DNP legs excluded; unmatched counts reported',
                         'BH across cluster-t p-values; few independent days and dependence limit calibration; exploratory only',
                         'Spearman bootstrap CI uses fixed within-sample ranks; model-residual point estimate uses all days']}
    (output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    q = sub.add_parser('pack')
    q.add_argument('--ledger-dir', required=True)
    q.add_argument('--boxscore', required=True)
    q.add_argument('--output-dir', required=True)
    q.set_defaults(func=pack)
    q = sub.add_parser('analyze')
    q.add_argument('--input-dir', required=True)
    q.add_argument('--output-dir', required=True)
    q.add_argument('--bootstrap', type=int, default=399)
    q.add_argument('--seed', type=int, default=42)
    q.set_defaults(func=analyze)
    args = p.parse_args()
    if getattr(args, 'bootstrap', 20) < 20:
        p.error('bootstrap must be >= 20')
    args.func(args)


if __name__ == '__main__':
    main()
