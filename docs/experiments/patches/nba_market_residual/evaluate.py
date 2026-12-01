"""Frozen forward tests of published NBA probability residuals, by market."""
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

START = '2026-12-01'
CHECKPOINT = {'days': 30, 'flagged_legs': 3000}
TESTS = {'AST': ('ast', 'EXP-20261201-02'), 'FG3': ('fg3m', 'EXP-20261201-03')}
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
REPORTS = Path.home() / 'WongChoiData/NBA_Market_Eval/reports'


def legs(root=None):
    out = []
    for path in sorted(Path(root or LEDGER).glob('????-??-??.jsonl')):
        if path.stem < START:
            continue
        models, settlements = defaultdict(list), {}
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            key = ledger_api._leg_key(r)
            if r.get('row_type') in ('model_obs', 'ou_model_obs'):
                models[key].append(r)
            elif r.get('row_type') == 'settlement':
                settlements.setdefault(key, r)
        for key, observations in models.items():
            sid = ledger_api._choose_snapshot(observations)
            m = next((r for r in observations if sid is not None and r.get('snapshot_id') == sid and ledger_api._pre_tip(r)), None)
            s = settlements.get(key, {})
            if (not m or m.get('market') not in ('ast', 'fg3m')
                    or not m.get('player') or (m.get('side') or 'over') not in ('over', 'under')
                    or s.get('outcome') == 'void' or s.get('y') not in (0, 1)):
                continue
            try:
                p = float(m['p_final'])
                line = float(m['line'])
            except (TypeError, ValueError, KeyError):
                continue
            if not 0 <= p <= 1 or not math.isfinite(line) or line % 1 != .5:
                continue
            out.append({'d': path.stem, 'player': m['player'], 'line': line, 'market': m['market'],
                        'side': m.get('side') or 'over', 'p': p, 'y': s['y']})
    return out


def _primary_rows(rows):
    selected = {}
    for r in rows:
        key = (r['d'], r['player'], r['market'], r['line'])
        if key not in selected or (r['side'] == 'over' and selected[key]['side'] != 'over'):
            selected[key] = r
    return [{**r, 'y': 1 - r['y'], 'p': 1 - r['p']} if r['side'] == 'under' else r
            for r in selected.values()]


def _cut(rows, market):
    grouped = defaultdict(list)
    for r in rows:
        if r['market'] == market and r['d'] >= START:
            grouped[r['d']].append(r)
    taken = []
    for i, day in enumerate(sorted(grouped), 1):
        taken.extend(grouped[day])
        if i >= 30 and len(_primary_rows(taken)) >= 3000:
            return taken, True
    return taken, False


def status(ledger=None, analysis=None, *, rows=None):
    rows = legs(ledger) if rows is None else rows
    result = {}
    for test, (market, _) in TESTS.items():
        selected, ready = _cut(rows, market)
        result[test] = {'days': len({r['d'] for r in selected}), 'flagged_legs': len(_primary_rows(selected)),
                        'checkpoint': dict(CHECKPOINT), 'ready': ready}
    return result


def _judge(rows, test):
    primary = _primary_rows(rows)
    groups = defaultdict(list)
    for r in primary:
        groups[r['d']].append(r['y'] - r['p'])
    days = sorted(groups)
    rng = random.Random(20261130)
    samples = []
    for _ in range(5000):
        values = [x for d in (rng.choice(days) for _ in days) for x in groups[d]]
        samples.append(sum(values) / len(values))
    samples.sort()
    lo, hi = samples[125], samples[4874]
    def above(a, b):
        return a > b and not math.isclose(a, b, rel_tol=0, abs_tol=1e-12)

    if test == 'AST':
        verdict = 'supported' if above(lo, .01) else 'rejected' if above(.01, hi) else 'undecided'
    else:
        verdict = 'supported' if above(-.01, hi) else 'rejected' if above(lo, -.01) else 'undecided'
    sides = {}
    for side in ('over', 'under'):
        subset = [r for r in rows if r['side'] == side]
        sides[side] = {'n': len(subset), 'residual': sum(r['y'] - r['p'] for r in subset) / len(subset) if subset else None}
    return {'test': test, 'experiment': TESTS[test][1], 'status': 'decided', 'verdict': verdict,
            'n_legs': len(primary), 'days': len(days), 'primary_delta': sum(r['y'] - r['p'] for r in primary) / len(primary),
            'ci95': [lo, hi], 'sides': sides}


def evaluate(ledger=None, analysis=None, out_dir=None, *, only=None, rows=None):
    out = {}
    for test, (market, exp) in TESTS.items():
        if only and only != test:
            continue
        path = Path(out_dir or REPORTS) / f'{exp}-{test}-result.json'
        if path.exists():
            out[test] = json.loads(path.read_text(encoding='utf-8'))
            continue
        if rows is None:
            rows = legs(ledger)
        selected, ready = _cut(rows, market)
        if not ready:
            out[test] = {'status': 'not_ready', **status(rows=rows)[test]}
            continue
        result = _judge(selected, test)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                             prefix=f'.{path.name}.', delete=False) as f:
                tmp = Path(f.name)
                json.dump(result, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.link(tmp, path)
        except FileExistsError:
            result = json.loads(path.read_text(encoding='utf-8'))
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        out[test] = result
    return out


if __name__ == '__main__':
    print(json.dumps(status(), ensure_ascii=False, indent=2))
