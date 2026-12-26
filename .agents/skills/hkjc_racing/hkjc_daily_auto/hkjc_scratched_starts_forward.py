"""Paired day-bootstrap calculation for EXP-20261216-18 (not wired to live)."""
from __future__ import annotations

import math
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np


def collect(root, since, today, *, excluded=None):
    """Pair sealed pre-race shadows with official starters; fail closed on gaps."""
    from hkjc_forward_tracker import _meetings, _results_races
    from hkjc_shadow_monitor import _prerace_snapshot
    core_dir = Path(__file__).resolve().parents[2] / 'shared_racing' / 'race_reflector' / 'scripts'
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from unified_reflector_core import publication
    from wongchoi_paths import SnapshotArchiveOffline
    requires_receipt = publication.requires_receipt

    days = {}
    for meeting in _meetings(Path(root), since):
        day = meeting.name[:10]
        if day > today or len(days) >= 30:
            break
        results = _results_races(meeting)
        if not results:
            continue
        try:
            snapshot, manifest = _prerace_snapshot(meeting)
        except SnapshotArchiveOffline:
            raise
        except publication.PublicationUnverified:
            if not requires_receipt(meeting):
                raise
            if excluded is not None:   # 收據補唔返；剔走呢日，唔好令之後每次評估都撞同一日
                excluded[meeting.name] = 'publication_unverified'
            continue
        filename = 'HKJC_Scratched_Starts_Shadow.json'
        path = snapshot / filename
        expected = {row['name']: row['sha256'] for row in manifest['files']}
        if filename not in expected or not path.is_file():
            if excluded is not None:
                excluded[meeting.name] = 'shadow_missing'
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected.get(filename):
            if excluded is not None:
                excluded[meeting.name] = 'shadow_hash_mismatch'
            continue
        payload = json.loads(raw)
        if payload['meeting'] != meeting.name:
            raise ValueError(f'{meeting.name}: shadow identity mismatch')
        mismatches = {str(x['race']) for x in payload['control_mismatch']}
        pairs = []
        for race, rows in payload['races'].items():
            if str(race) in mismatches:
                continue
            if race not in results:
                raise ValueError(f'{meeting.name} race {race}: missing result')
            field = {str(row['horse_no']): row for row in rows}
            if len(field) != len(rows) or not any(row['new_starts'] != row['legacy_starts'] for row in rows):
                raise ValueError(f'{meeting.name} race {race}: invalid shadow field')
            result_rows = results[race]['results']
            result_map = {str(row['horse_no']): str(row['pos']).strip().upper() for row in result_rows}
            if len(result_map) != len(result_rows):
                raise ValueError(f'{meeting.name} race {race}: duplicate result')
            withdrawn = {n for n, pos in result_map.items() if pos in {'退出', 'W'} or pos.startswith(('WV', 'WX'))}
            starters = set(result_map) - withdrawn
            if not starters or starters != set(field) - withdrawn or any(not result_map[n] for n in starters):
                raise ValueError(f'{meeting.name} race {race}: incomplete starter pairing')
            if not any(field[n]['new_starts'] != field[n]['legacy_starts'] for n in starters):
                continue
            winners = [n for n in starters if result_map[n] == '1']
            if len(winners) != 1:
                raise ValueError(f'{meeting.name} race {race}: winner ambiguous')
            winner = winners[0]
            probabilities = []
            for key in ('new_win_probability', 'legacy_win_probability'):
                vals = {n: float(field[n][key]) for n in starters}
                if any(not math.isfinite(v) or v <= 0 or v > 1 for v in vals.values()):
                    raise ValueError(f'{meeting.name} race {race}: invalid probability')
                probabilities.append(vals[winner] / sum(vals.values()))
            pairs.append(tuple(probabilities))
        if pairs:
            days.setdefault(day, []).extend(pairs)
    return days


def evaluate(days, today):
    """Evaluate first 30 completed days; each race is (new, legacy) winner probabilities.

    Only days containing eligible races count. The caller must establish that
    all affected races were captured and matched to pre-race predictions/results.
    """
    date.fromisoformat(today)
    selected = sorted(d for d in days if d >= '2026-12-17' and d <= today and days[d])[:30]
    for day in selected:
        date.fromisoformat(day)
    result = {'count': len(selected), 'races': sum(len(days[d]) for d in selected)}
    if len(selected) < 30:
        return result
    result['cutoff_day'] = selected[-1]
    grouped = []
    for day in selected:
        values = []
        for new, legacy in days[day]:
            new, legacy = float(new), float(legacy)
            if not (math.isfinite(new) and math.isfinite(legacy) and 0 < new <= 1 and 0 < legacy <= 1):
                raise ValueError('invalid winner probability')
            values.append(math.log(legacy) - math.log(new))
        grouped.append(values)
    if sum(bool(v) for v in grouped) < 2:
        return result
    sums = np.array([sum(v) for v in grouped])
    counts = np.array([len(v) for v in grouped])
    rng = np.random.default_rng(20261216)
    indices = rng.integers(0, len(grouped), size=(2000, len(grouped)))
    denominators = counts[indices].sum(axis=1)
    valid = denominators > 0
    ci = np.quantile(sums[indices].sum(axis=1)[valid] / denominators[valid], [0.025, 0.975])
    return {**result, 'mean': float(sums.sum() / counts.sum()), 'ci': ci.tolist(),
            'verdict': 'withdraw' if ci[0] > 0 else 'keep'}
