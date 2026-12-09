"""NBA registered arm blind-phase primitives. Runner integration is pending.

This module deliberately contains no result or production-data reader.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import nba_registered_arm


def paired_probabilities(rows, frozen):
    """Pair the published probability with the frozen treatment, per leg."""
    paired = []
    for row in rows:
        group = row['group']
        p = row['p_final']
        identity = row.get('probability_model_id')
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError('missing probability model id')
        b = nba_registered_arm.apply_offset(p, group, frozen)
        paired.append({**row, 'a': p, 'b': b})
    return paired


def forward_counts(arm, legs, excluded=None):
    """Count unique matched legs, games and Sydney dates through the first full day."""
    by_key = {}
    for leg in legs:
        key = tuple(leg[k] for k in ('date', 'game', 'player', 'market', 'line', 'side'))
        date.fromisoformat(key[0])
        if key in by_key and by_key[key] != leg:
            raise ValueError('conflicting duplicate leg')
        by_key[key] = leg
    rows = list(by_key.values())
    daily = Counter(row['date'] for row in rows)
    total = 0
    cutoff = None
    days_at_cutoff = None
    for days, day in enumerate(sorted(daily), 1):
        total += daily[day]
        if total >= arm['manifest']['dsl']['N'] and days >= arm['manifest']['dsl']['min_days']:
            cutoff, days_at_cutoff = day, days
            break
    return {'legs': len(rows), 'games': len({(r['date'], r['game']) for r in rows}),
            'days': len(daily), 'excluded': dict(excluded or {}), 'cutoff': cutoff,
            'legs_at_cutoff': total if cutoff else None, 'days_at_cutoff': days_at_cutoff}


def status(arm, legs, sources, today=None):
    """Report blind progress; unavailable witness always pauses collection."""
    from zoneinfo import ZoneInfo
    counts = forward_counts(arm, legs, sources.get('excluded'))
    paused = bool(sources.get('offline'))
    today = today or datetime.now(ZoneInfo('Australia/Sydney')).date()
    expired = not paused and not counts['cutoff'] and today > date.fromisoformat(arm['manifest']['dsl']['end_date'])
    state = 'paused' if paused else 'ready' if counts['cutoff'] else 'expired' if expired else 'collecting'
    return {'arm_id': arm['manifest']['arm_id'], 'manifest_sha256': arm['manifest_sha256'],
            'state': state, 'paused': paused, 'ready': state == 'ready', 'expired': expired,
            'counts': counts, 'sources': sources, 'outcomes_visible': False,
            'generated_at': datetime.now(timezone.utc).isoformat()}


def seal_once(path, payload):
    """Use the existing immutable, atomic seal implementation."""
    from hkjc_registered_forward import seal_once as seal
    return seal(path, payload)
