"""Prospective residual monitoring for the two 12-13 correctness fixes."""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

SHARED = Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))
import model_probability as M

SINCE = '2026-12-17'
DEADLINE = '2027-07-31'
FLAGS = {'samedist': 'samedist_fixed', 'foreign': 'foreign_starts_fixed'}


def collect(root, today):
    # Same population as post_review; archived snapshots must never be silently omitted.
    races, _ = M.collect('hkjc', root, until=(date.fromisoformat(today) + timedelta(days=1)).isoformat(), fail_offline=True)
    core = M._core()
    meetings = {m.name: m for m in M.meeting_list('hkjc', root)}
    races = [r for r in races if r.get('published_at') and r['meeting'] in meetings
             and core.first_post_time(meetings[r['meeting']]) is not None]
    wf = M.walk_forward(races, 'hkjc')
    days = defaultdict(lambda: defaultdict(list))
    for race in M.eligible(races, 'hkjc'):
        day = race['date']
        if day < SINCE or day > today:
            continue
        if day not in wf:
            raise ValueError(f'{day}: 校準資料不足')
        logic = json.loads((Path(race['snapshot_path']) / f"Race_{race['race']}_Logic.json").read_text(encoding='utf-8'))
        horses = logic['horses']
        probs = M.top3_probs([row['ability'] for row in race['rows']], wf[day], 'hkjc')
        for row, p in zip(race['rows'], probs):
            horse = horses[str(row['n'])]
            flags = horse.get('fix_flags') or {}
            for name, flag in FLAGS.items():
                if flags.get(flag) is True:
                    days[day][name].append(int(row['pos'] <= 3) - float(p))
        days[day]  # include eligible live days without affected horses
    return dict(days)


def evaluate(days, kind, today):
    selected, values, trigger = [], [], None
    for day in sorted(days):
        if day > today:
            break
        selected.append(day)
        values.extend(days[day].get(kind, []))
        if trigger is None and ((kind == 'samedist' and len(selected) >= 40)
                                or (kind == 'foreign' and len(values) >= 60)):
            trigger = day
        if trigger is None and kind == 'foreign' and day >= DEADLINE:
            trigger = DEADLINE
        if trigger and sum(bool(days[d].get(kind, [])) for d in selected) >= 2:
            break
    if kind == 'foreign' and not trigger and today >= DEADLINE:
        trigger = DEADLINE
    count = len(selected) if kind == 'samedist' else len(values)
    result = {'count': count, 'days': len(selected), 'horses': len(values)}
    grouped = [days[d].get(kind, []) for d in selected]
    if not trigger or sum(bool(v) for v in grouped) < 2:
        return result
    sums = np.array([sum(v) for v in grouped])
    ns = np.array([len(v) for v in grouped])
    rng = np.random.default_rng(20261216)
    idx = rng.integers(0, len(grouped), size=(5000, len(grouped)))
    denominators = ns[idx].sum(axis=1)
    valid = denominators > 0
    ci = np.quantile(sums[idx].sum(axis=1)[valid] / denominators[valid], [.025, .975])
    if not np.isfinite(ci).all():
        raise ValueError('信賴區間非有限數值')
    return {**result, 'trigger': trigger, 'mean': float(sums.sum() / ns.sum()),
            'ci': ci.tolist(), 'verdict': 'withdraw' if ci[1] < 0 else 'keep'}
