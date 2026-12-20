"""Frozen v2 versus contemporaneous v1 paper card rollback checkpoint.

Only recorded, settled shadow decisions are used. Resample whole game days jointly.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

TEST = 'FEATURED_V2_ROLLBACK'
EXPERIMENT = 'EXP-20261220-01'
START = '2026-12-22'
NEED = 150


def _days(analysis):
    base = Path(analysis) / 'research' / 'featured_shadow'
    result = []
    for path in sorted(base.glob('*.results.json')):
        day = path.name.removesuffix('.results.json')
        if day < START:
            continue
        decision = base / f'{day}.json'
        raw = decision.read_bytes()
        data = json.loads(path.read_text())
        if data.get('decision_sha256') != hashlib.sha256(raw).hexdigest():
            raise ValueError(f'{day}: decision hash mismatch')
        arms = data.get('arms') or {}
        if 'v1_shadow' not in arms or 'baseline' not in arms:
            continue
        a, b = arms['baseline'], arms['v1_shadow']
        if any(r.get('state') not in ('won', 'lost', 'void') for r in a + b):
            continue
        def profits(rows):
            out = []
            for row in rows:
                if row['state'] == 'void':
                    continue
                value = row.get('profit')
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f'{day}: missing settlement profit')
                out.append(float(value))
            return out
        result.append((day, profits(a), profits(b)))
    return result


def status(ledger=None, analysis=None):
    days = _days(analysis)
    n = sum(len(a) for _, a, _ in days)
    return {TEST: {'bets': n, 'days': len(days), 'checkpoint': {'bets': NEED}, 'ready': n >= NEED}}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None):
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f'{EXPERIMENT}-{TEST}-result.json'
    if path.is_file():
        return {TEST: json.loads(path.read_text())}
    days, n = [], 0
    for day in _days(analysis):
        days.append(day)
        n += len(day[1])
        if n >= NEED:
            break
    if n < NEED:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    def difference(sample):
        a = [x for _, aa, _ in sample for x in aa]
        b = [x for _, _, bb in sample for x in bb]
        return sum(a) / len(a) - sum(b) / len(b) if a and b else None
    delta = difference(days)
    if delta is None or len(days) < 2:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    rng = random.Random(20261220)
    samples = []
    for _ in range(10000):
        value = difference(rng.choices(days, k=len(days)))
        if value is not None:
            samples.append(value)
    samples.sort()
    if len(samples) < 9500:
        return {TEST: {'status': 'not_ready', 'bets': n}}
    lo, hi = samples[int(.025 * len(samples))], samples[int(.975 * len(samples))]
    result = {'test': TEST, 'n_bets': n, 'baseline_bets': sum(len(b) for _, _, b in days),
              'days': len(days), 'through': days[-1][0], 'primary_delta': delta,
              'ci95': [lo, hi], 'verdict': 'recommend_rollback' if lo < -.05 else 'continue'}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    except FileExistsError:
        result = json.loads(path.read_text())
    return {TEST: result}
