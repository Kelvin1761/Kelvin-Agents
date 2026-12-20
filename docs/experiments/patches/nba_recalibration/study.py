#!/usr/bin/env python3
"""Preregistered, read-only sealed milestone calibration study."""
import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit

ROOT = Path(__file__).resolve().parents[4]
SOURCE = Path('/private/tmp/wc-claude-sgmbuf')  # frozen source worktree used by calibration.py
sys.path[:0] = [str(SOURCE / '.agents/skills/nba'), str(SOURCE / '.agents/skills/nba/nba_daily_auto'), str(SOURCE / 'Horse_Racing_Dashboard/backend')]
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.model import nb_median
from services.nba_tracking import _key, _verified_settlement

ROOTS = [Path.home() / 'WongChoiData/Wong Choi NBA Analysis', Path('/Users/imac/wongchoi-scheduler')]
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
STATS = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': 'FG3M'}
START, END = date(2026, 11, 11), date(2026, 12, 20)
OUT = Path(__file__).with_name('results.json')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def snapshot(day):
    found = []
    for root in ROOTS:
        folder = root / (day + ' NBA Analysis') / '_prediction_snapshots'
        manifests = {}
        for path in folder.glob('*/manifest.json'):
            m = json.loads(path.read_text())
            if m.get('snapshot_role') == 'production' and m.get('target_date') == day:
                manifests[path.parent.name] = (path, m)
        found.append(manifests)
    common = sorted(set(found[0]) & set(found[1]))
    if not common:
        return None
    matched = [k for k in common if sha(found[0][k][0]) == sha(found[1][k][0])]
    if len(matched) != 1 or len(found[0]) != 1 or len(found[1]) != 1:
        raise ValueError(f'{day}: ambiguous or unequal production manifests')
    path, manifest = found[0][matched[0]]
    captured = datetime.fromisoformat(manifest['created_at'])
    if captured.hour != 21 or captured.date() != date.fromisoformat(day) - timedelta(days=1):
        raise ValueError(f'{day}: invalid production time')
    return path.parent, manifest

def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

def before_cutoff(row):
    try:
        stamp = datetime.fromisoformat(row['settled_at'].replace('Z', '+00:00'))
        return stamp.utcoffset() is not None and stamp < datetime(2026, 12, 22, tzinfo=ZoneInfo('Australia/Sydney'))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False

def load():
    rows, missing = [], []
    for offset in range((END - START).days + 1):
        day = (START + timedelta(days=offset)).isoformat()
        snap = snapshot(day)
        if not snap:
            missing.append(day)
            continue
        folder, manifest = snap
        entries = {e['name']: e for e in manifest['files']}
        settlements, excluded = {}, set()
        ledger = LEDGER / (day + '.jsonl')
        if ledger.exists():
            for line in ledger.open():
                if '"settlement"' not in line and '"no_prediction"' not in line:
                    continue
                row = json.loads(line)
                if row.get('target_date') != day:
                    continue
                if row.get('row_type') == 'no_prediction':
                    excluded.add(row.get('game_tag'))
                elif row.get('row_type') == 'settlement' and row.get('outcome') in ('hit', 'miss', 'void') and before_cutoff(row) and _verified_settlement(row):
                    settlements.setdefault(_key(row.get('game_tag'), row), row)
        if None in excluded:
            continue
        for tag in manifest.get('game_tags', []):
            if tag in excluded or tag in manifest.get('blocked_game_tags', []):
                continue
            names = [f'Game_{tag}_Full_Analysis.md', f'Game_{tag}_Full_Analysis.md.market_legs.json', f'Sportsbet_Odds_{tag}.json']
            for name in names:
                path, entry = folder / name, entries[name]
                if not path.is_file() or path.stat().st_size != entry['bytes'] or sha(path) != entry['sha256']:
                    raise ValueError(f'seal failure {day} {tag} {name}')
            side = json.loads((folder / names[1]).read_text())
            odds = json.loads((folder / names[2]).read_text())
            if datetime.fromisoformat(manifest['created_at']) >= datetime.fromisoformat(odds['event_start_time'].replace('Z', '+00:00')):
                continue
            grouped = defaultdict(list)
            for leg in side.get('legs', []):
                grouped[_key(tag, leg)].append(leg)
            for key, legs in grouped.items():
                if len(legs) != 1:
                    continue
                leg = legs[0]
                line, price, p, market = (leg.get(k) for k in ('line', 'price', 'p_final', 'market'))
                if (market not in STATS or leg.get('side', 'over') != 'over' or not number(line)
                    or not float(line).is_integer() or not number(price) or price <= 1 or not number(p) or not 0 <= p <= 1):
                    continue
                buffer = signed_buffer({'player': leg.get('player'), 'market': market, 'ou_line': line, 'side': 'over'}, side['legs'])
                if buffer is None or nb_median(line + buffer, STATS[market]) <= line:
                    continue
                outcome = settlements.get(key)
                if not outcome or outcome.get('outcome') == 'void':
                    continue
                hit = int(outcome['actual'] >= line)
                if (outcome['outcome'] == 'hit') != bool(hit):
                    continue
                rows.append({'day': day, 'tag': tag, 'player': leg.get('player'), 'market': market, 'line': line, 'price': price, 'p': p, 'buffer': buffer, 'hit': hit})
    return rows, missing

def design(rows, buffer):
    p = np.clip([r['p'] for r in rows], 1e-6, 1 - 1e-6)
    columns = [np.ones(len(rows)), logit(p)]
    if buffer:
        columns.append(np.minimum([r['buffer'] for r in rows], 4))
    return np.column_stack(columns)

def fit(rows, buffer):
    x, y = design(rows, buffer), np.array([r['hit'] for r in rows])
    def objective(b):
        z = x @ b
        return np.logaddexp(0, z).sum() - y @ z
    def gradient(b):
        return x.T @ (expit(x @ b) - y)
    result = minimize(objective, np.r_[0., 1., np.zeros(x.shape[1] - 2)], jac=gradient, method='BFGS', options={'gtol': 1e-7})
    if np.max(np.abs(gradient(result.x))) > 1e-4:
        raise RuntimeError(f'fit failed: {result.message}, gradient={gradient(result.x)}')
    return result.x

def main():
    rows, missing = load()
    train = [r for r in rows if r['day'] <= '2026-11-30']
    test = [r for r in rows if r['day'] >= '2026-12-01']
    y = np.array([r['hit'] for r in test]); p = np.clip(np.array([r['p'] for r in test]), 1e-6, 1 - 1e-6)
    models = {'reference': p}
    coefficients = {}
    for name, flag in [('C1', False), ('C2', True)]:
        b = fit(train, flag); coefficients[name] = b.tolist()
        models[name] = np.clip(expit(design(test, flag) @ b), 1e-6, 1 - 1e-6)
    loss = lambda q: -(y * np.log(q) + (1-y) * np.log1p(-q))
    days = sorted({r['day'] for r in test}); groups = {d: np.array([i for i, r in enumerate(test) if r['day'] == d]) for d in days}
    rng = np.random.default_rng(20261221)
    draws = rng.integers(0, len(days), size=(2000, len(days)))
    out = {'train_n': len(train), 'test_n': len(test), 'train_days': len({r['day'] for r in train}), 'test_days': len(days), 'missing_snapshots': missing, 'coefficients': coefficients, 'seed': 20261221, 'clip': 1e-6, 'models': {}}
    pvals = {}
    for name, q in models.items():
        bins = []
        for low in np.arange(0, 1, .1):
            mask = (q >= low) & ((q < low+.1) if low < .89 else (q <= 1))
            if mask.any(): bins.append({'range': [round(float(low), 1), round(float(low+.1), 1)], 'n': int(mask.sum()), 'mean_p': float(q[mask].mean()), 'hit_rate': float(y[mask].mean())})
        result = {'logloss': float(loss(q).mean()), 'brier': float(np.mean((q-y)**2)), 'reliability': bins}
        if name != 'reference':
            delta = loss(q) - loss(p)
            sums = np.array([delta[groups[d]].sum() for d in days]); ns = np.array([len(groups[d]) for d in days])
            boot = sums[draws].sum(axis=1) / ns[draws].sum(axis=1)
            ci = np.quantile(boot, [.025, .975]); estimate = float(delta.mean())
            # Centred, two-sided cluster bootstrap test of the null; Holm adjusted below.
            pv = min(1., 2 * min((np.count_nonzero(boot - estimate <= -estimate)+1)/2001, (np.count_nonzero(boot - estimate >= -estimate)+1)/2001))
            pvals[name] = pv
            result.update(delta_logloss=estimate, ci95=ci.tolist(), verdict='有改善' if ci[1] < 0 else '更差' if ci[0] > 0 else '未證明', bootstrap_p_two_sided=pv)
        out['models'][name] = result
    ordered = sorted(pvals, key=pvals.get); previous = 0
    for i, name in enumerate(ordered):
        previous = max(previous, min(1., pvals[name]*(len(ordered)-i)))
        out['models'][name]['holm_p'] = previous
    # Descriptive proxy only: choose from verified settled sample, so this is not
    # a pre-tip replay and cannot estimate changes in published cards.
    pair_groups = defaultdict(list)
    for i, row in enumerate(test):
        if row['buffer'] >= 3:
            pair_groups[(row['day'], row['tag'])].append((i, row))
    pairs = []
    for group in pair_groups.values():
        group.sort(key=lambda item: (-item[1]['buffer'], -item[1]['p'], item[1]['player'], item[1]['market'], item[1]['line']))
        picked = []
        for item in group:
            if not any(other[1]['player'] == item[1]['player'] for other in picked):
                picked.append(item)
            if len(picked) == 2:
                break
        if len(picked) == 2:
            pairs.append([item[0] for item in picked])
    out['settled_high_buffer_pair_proxy'] = {'threshold': 3, 'n_pairs': len(pairs), 'independence_product_mean': {name: float(np.mean([q[a] * q[b] for a, b in pairs])) for name, q in models.items()} if pairs else {}, 'limitation': 'Retrospective settled-only sample; product assumes independence; not actual SGM joint probability or pre-tip selection.'}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
