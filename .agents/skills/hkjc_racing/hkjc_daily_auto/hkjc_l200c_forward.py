"""Paired L200C forward evaluation from sealed pre-race predictions only."""
from __future__ import annotations

import hashlib
import json
import math
import logging
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

SHARED = Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'
AUTO = Path(__file__).resolve().parents[1] / 'hkjc_wong_choi_auto' / 'scripts'
for path in (SHARED, AUTO):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import model_probability as M
from hkjc_shadow_monitor import _prerace_snapshot, _first_post_time


def paired(root, since):
    # Identical training population to post_review._build; offline data must not
    # silently change the historical fit or the first-enough verdict.
    races, _ = M.collect('hkjc', root, fail_offline=True)
    core = M._core()
    meetings = {m.name: m for m in M.meeting_list('hkjc', root)}
    races = [r for r in races if r.get('published_at') and r['meeting'] in meetings
             and core.first_post_time(meetings[r['meeting']]) is not None]
    wf = M.walk_forward(races, 'hkjc')
    cache = {}
    out = []
    for race in M.eligible(races, 'hkjc'):
        day, name = race['date'], race['meeting']
        if day < since or day not in wf:
            continue
        meeting = meetings[name]
        if name not in cache:
            try:
                snap, _ = _prerace_snapshot(meeting)
                if str(snap.resolve()) != race.get('snapshot_path'):
                    raise ValueError('raw snapshot differs from shadow snapshot')
                shadow = json.loads((meeting / 'L200C_Shadow' / snap.name / 'L200C_Shadow.json').read_text())
                captured = datetime.fromisoformat(shadow['captured_at'])
                post = _first_post_time(meeting)
                manifest_hash = hashlib.sha256((snap / 'manifest.json').read_bytes()).hexdigest()
                if (race.get('snapshot_manifest_sha256') != manifest_hash
                        or shadow['snapshot'] != snap.name or shadow['manifest_sha256'] != manifest_hash
                        or captured.tzinfo is None or post is None or post.tzinfo is None or captured >= post):
                    raise ValueError('invalid shadow provenance')
                cache[name] = shadow['races']
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                logging.warning("L200C skipping %s: %s", name, exc)
                cache[name] = {}
        features = cache[name].get(str(race['race']), {})
        try:
            delta = [float(features[str(row['n'])]['l200c_delta']) for row in race['rows']]
            if not all(math.isfinite(x) for x in delta):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        ability = [row['ability'] for row in race['rows']]
        base = M.top3_probs(ability, wf[day], 'hkjc')
        cand = M.top3_probs(np.asarray(ability) + delta, wf[day], 'hkjc')
        y = np.asarray([int(row['pos'] <= 3) for row in race['rows']])
        if not (y.any() and (1-y).any()):
            continue
        losses = -(y * np.log(cand / base) + (1-y) * np.log((1-cand)/(1-base)))
        def auc(p):
            diff = p[y == 1, None] - p[None, y == 0]
            return float(((diff > 0) + 0.5 * (diff == 0)).mean())
        out.append((day, float(losses.sum()), len(y), auc(cand)-auc(base)))
    return out


def evaluate(rows, seed=7, draws=10000):
    days = defaultdict(list)
    for day, loss, n, auc in rows:
        days[day].append((loss, n, auc))
    if len(days) < 3:
        raise ValueError('少於三個賽日，無法計算 bootstrap 信賴區間')
    grouped = np.array([[sum(x[0] for x in v), sum(x[1] for x in v),
                         sum(x[2] for x in v), len(v)] for v in days.values()])
    totals = grouped.sum(axis=0)
    rng = np.random.default_rng(seed)
    sample = grouped[rng.integers(0, len(grouped), size=(draws, len(grouped)))].sum(axis=1)
    loss = float(totals[0]/totals[1])
    auc = float(totals[2]/totals[3])
    loss_ci = np.quantile(sample[:, 0]/sample[:, 1], [0.025, 0.975]).tolist()
    auc_ci = np.quantile(sample[:, 2]/sample[:, 3], [0.025, 0.975]).tolist()
    finite = all(math.isfinite(x) for x in [loss, auc, *loss_ci, *auc_ci])
    return {'count': len(rows), 'days': len(days), 'delta_log_loss': loss,
            'log_loss_ci': loss_ci, 'delta_auc': auc, 'auc_ci': auc_ci,
            'verdict': ('資料不足' if not finite else
                        '唔上線' if loss >= 0 or auc_ci[0] <= -0.0015 else '可考慮上線（等 Kelvin 決定）')}
