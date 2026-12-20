"""EXP-20261214-05 draft: day-cluster paired ROI comparisons, paper only.

At a checkpoint include the whole crossing day for both arms (never truncate a day).
Wait for all selected bets on included days to settle; voids have no stake. Missing
buffer projections block that arm. Missing days and games are reported as zero bets.
"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timezone
from pathlib import Path

START = '2026-12-15'
EXPERIMENT = 'EXP-20261214-05'
SEED, DRAWS = 20261214, 2000
LOOKS = {'BUF500': ('buffer_ge_0_5', 500), 'BUF2500': ('buffer_ge_0_5', 2500),
         'BAL500': ('ou_balanced', 500), 'BAL2500': ('ou_balanced', 2500)}


def _load(analysis):
    root = Path(analysis or Path.home() / 'WongChoiData' / 'Wong Choi NBA Analysis')
    folder = root / 'research' / 'featured_shadow'
    days = []
    paths = {path.stem: path for path in folder.glob('????-??-??.json') if path.stem >= START}
    expected = {p.name[:10] for p in root.glob('????-??-?? NBA Analysis*')
                if p.is_dir() and p.name[:10] >= START}
    # A missing day is a zero-bet observation, not a broken checkpoint.
    for day in sorted(set(paths) | expected):
        path = paths.get(day)
        if path is None:
            days.append(({'date': day, 'missing': [{'reason': 'missing_decision'}]},
                         {'arms': {arm: [] for arm in ('baseline', 'buffer_ge_0_5', 'ou_balanced')}}))
            continue
        decision = json.loads(path.read_text())
        result_path = path.with_name(path.stem + '.results.json')
        result = json.loads(result_path.read_text()) if result_path.exists() else None
        if result and result.get('decision_sha256') != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError(f'decision hash mismatch: {path.name}')
        days.append((decision, result))
    return days


def _cohort(days, arm, need):
    selected, baseline = [], []
    missing = 0
    for decision, result in days:
        if arm == 'buffer_ge_0_5':
            missing += len(decision.get('unknown_buffer') or [])
        if result is None:
            return selected, baseline, missing, 'awaiting_settlement'
        groups = result['arms']
        a, b = groups[arm], groups.get('v1_shadow', groups['baseline'])
        if any(r.get('state') not in ('won', 'lost', 'void') for r in a + b):
            return selected, baseline, missing, 'awaiting_settlement'
        selected.extend(r for r in a if r['state'] in ('won', 'lost'))
        baseline.extend(r for r in b if r['state'] in ('won', 'lost'))
        if len(selected) >= need:
            return selected, baseline, missing, None
    return selected, baseline, missing, None


def status(ledger=None, analysis=None, *, days=None):
    days = _load(analysis) if days is None else days
    out = {}
    for name, (arm, need) in LOOKS.items():
        selected, baseline, missing, reason = _cohort(days, arm, need)
        if missing:
            reason = 'missing_buffer_projection'
        elif not baseline and len(selected) >= need:
            reason = 'missing_baseline'
        cutoff = selected[-1]['day'] if len(selected) >= need else None
        missing_days = [d['date'] for d, _ in days if d.get('missing') and (cutoff is None or d['date'] <= cutoff)]
        out[name] = {'missing_days': len(missing_days), 'missing_dates': missing_days, 'bets': len(selected), 'baseline_bets': len(baseline), 'unknown': missing,
                     'checkpoint': {'bets': need}, 'ready': len(selected) >= need and reason is None,
                     'blocked_reason': reason}
    return out


def _roi(rows):
    return sum((r['odds'] - 1) if r['state'] == 'won' else -1 for r in rows) / len(rows)


def _judge(name, selected, baseline, keys):
    by_day = {day: ([r for r in selected if r['day'] == day], [r for r in baseline if r['day'] == day]) for day in keys}
    rng, values = random.Random(SEED), []
    for _ in range(DRAWS):
        sampled = [by_day[rng.choice(keys)] for _ in keys]
        a = [r for x, _ in sampled for r in x]
        b = [r for _, x in sampled for r in x]
        if a and b:
            values.append(_roi(a) - _roi(b))
    if len(values) != DRAWS:
        raise ValueError('undefined bootstrap draw: a sampled cohort has no bets')
    values.sort()
    ci = [values[int(.025 * DRAWS)], values[int(.975 * DRAWS)]]
    interim = name.endswith('500') and not name.endswith('2500')
    return {'experiment': EXPERIMENT, 'test': name, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
            'n_bets': len(selected), 'baseline_bets': len(baseline), 'days': len(keys),
            'roi': _roi(selected), 'baseline_roi': _roi(baseline), 'primary_delta': _roi(selected) - _roi(baseline),
            'ci95': ci, 'seed': SEED, 'draws': DRAWS, 'cutoff_day': keys[-1],
            'cutoff_policy': 'whole crossing day for both arms', 'interim': interim,
            'stop': interim and ci[1] < -.05, 'pass': not interim and ci[0] > 0}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, days=None):
    days = _load(analysis) if days is None else days
    out_dir = Path(out_dir or Path.home() / 'WongChoiData' / 'NBA_Market_Eval' / 'reports')
    states = status(ledger, analysis, days=days)
    results = {}
    for name, (arm, need) in LOOKS.items():
        if only and name != only:
            continue
        path = out_dir / f'{EXPERIMENT}-{name}-result.json'
        if path.exists():
            results[name] = json.loads(path.read_text())
        elif not states[name]['ready']:
            results[name] = {'status': 'not_ready', **states[name]}
        else:
            selected, baseline, _, _ = _cohort(days, arm, need)
            cutoff = selected[-1]['day']
            keys = sorted({row['day'] for row in selected + baseline})
            result = _judge(name, selected, baseline, keys)
            missing_details = [{'date': d['date'], 'missing': d['missing']} for d, _ in days
                               if d.get('missing') and d['date'] <= cutoff]
            result.update(missing_days=len(missing_details), missing_details=missing_details)
            out_dir.mkdir(parents=True, exist_ok=True)
            try:
                with path.open('x', encoding='utf-8') as f:
                    json.dump(result, f, ensure_ascii=False, indent=2)
            except FileExistsError:
                result = json.loads(path.read_text())
            results[name] = result
    return results
