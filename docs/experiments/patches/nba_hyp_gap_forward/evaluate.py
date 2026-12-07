"""EXP-20261208-01: frozen, paper-only NBA hypothesis evaluation."""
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
from probability_gap import at_least

START = '2026-12-09'
EXP = 'EXP-20261208-01'
TEST = 'H_GAP'
CHECKPOINT = {'days': 30, 'flagged_legs': 3205}


def legs(ledger):
    rep = ledger_api.evaluate(root=Path(ledger).parent if Path(ledger).name == 'ledger' else Path(ledger), since=START, return_legs=True)
    out = []
    for leg in rep.get('legs', []):
        try:
            day = leg['key'][0]
            p, price, y = float(leg['p_final']), float(leg['price_at_model']), leg['y']
            if day < START or leg.get('outcome') == 'void' or not math.isfinite(p) or not 0 <= p <= 1 or not math.isfinite(price) or price <= 1:
                continue
            if at_least(1 / price - p, 0.05):
                out.append({'d': day, 'p': p, 'y': int(y) if y in (0, 1) else None})
        except (TypeError, ValueError, KeyError, IndexError):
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
        if len({r['d'] for r in taken}) >= 30 and len(taken) >= 3205:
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
    rng = random.Random(20261208)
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
