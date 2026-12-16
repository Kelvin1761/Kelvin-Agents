"""EXP-20261216-04: paper-only midband residual; Kelvin 12-16 破例批准.

Independent Bernoulli approximation: 80% power, two-sided alpha 0.05,
conservative SD 0.5 and effect 0.029 require ceil(((1.960+0.842)*0.5/0.029)^2)
= 2334 legs. Clustering can reduce actual power; this is not a guarantee.
"""
from __future__ import annotations
import json
import math
import os
import random
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/nba/nba_daily_auto'))
import nba_market_ledger as ledger_api
sys.path.insert(0, str(REPO / '.agents/skills/shared_wong_choi'))
from datetime import datetime
from zoneinfo import ZoneInfo

START = '2026-12-17'
START_AT = datetime(2026, 12, 17, tzinfo=ZoneInfo('Australia/Sydney'))
EXP = 'EXP-20261216-04'
TEST = 'H_MIDBAND'
CHECKPOINT = {'days': 30, 'flagged_legs': 2334}


def legs(ledger):
    rep = ledger_api.evaluate(root=Path(ledger).parent if Path(ledger).name == 'ledger' else Path(ledger), since=START, return_legs=True)
    out = []
    for leg in rep.get('legs', []):
        try:
            day = leg['key'][0]
            p, y = float(leg['p_final']), leg['y']
            created = datetime.fromisoformat(leg['snapshot_created_at'].replace('Z', '+00:00'))
            if created.tzinfo is None or created < START_AT:
                continue
            if day < START or leg.get('outcome') == 'void' or not math.isfinite(p) or not 0 <= p <= 1:
                continue
            if 0.4 <= p < 0.6:
                out.append({'d': day, 'p': p, 'y': int(y) if y in (0, 1) else None})
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            continue
    return out


def _cut(rows):
    grouped = defaultdict(list)
    for row in rows:
        if row['d'] >= START:
            grouped[row['d']].append(row)
    taken = []
    for day in sorted(grouped):
        taken.extend(grouped[day])
        if len({r['d'] for r in taken}) >= 30 and len(taken) >= 2334:
            return taken, all(r['y'] in (0, 1) for r in taken)
    return taken, False


def status(ledger, analysis, *, rows=None):
    rows = legs(ledger) if rows is None else rows
    selected, ready = _cut(rows)
    return {TEST: {'days': len({r['d'] for r in selected}), 'flagged_legs': len(selected),
                   'checkpoint': dict(CHECKPOINT), 'unsettled': sum(r['y'] not in (0, 1) for r in selected), 'ready': ready}}


def evaluate(ledger, analysis, out_dir, *, only=None, rows=None):
    if only and only != TEST:
        return {}
    path = Path(out_dir) / f'{EXP}-{TEST}-result.json'
    if path.exists():
        return {TEST: json.loads(path.read_text(encoding='utf-8'))}
    rows = legs(ledger) if rows is None else rows
    selected, ready = _cut(rows)
    if not ready:
        return {TEST: {'test': TEST, 'status': 'not_ready', **status(ledger, analysis, rows=rows)[TEST]}}
    groups = defaultdict(list)
    for r in selected:
        groups[r['d']].append(r['y'] - r['p'])
    days = sorted(groups)
    rng = random.Random(20261216)
    samples = []
    for _ in range(5000):
        values = [x for day in (rng.choice(days) for _ in days) for x in groups[day]]
        samples.append(sum(values) / len(values))
    samples.sort()
    lo, hi = samples[125], samples[4874]
    result = {'test': TEST, 'experiment': EXP, 'status': 'decided',
              'verdict': 'supported' if lo > 0 else 'rejected' if hi < 0 else 'undecided',
              'n_legs': len(selected), 'days': len(days),
              'primary_delta': sum(r['y'] - r['p'] for r in selected) / len(selected),
              'ci95': [lo, hi], 'cutoff': days[-1]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            result = json.loads(path.read_text(encoding='utf-8'))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return {TEST: result}
