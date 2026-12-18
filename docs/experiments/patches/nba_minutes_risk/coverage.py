#!/usr/bin/env python3
"""Pre-game snapshot coverage only; never opens results or dates after the dev cutoff."""
import json
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

START, END = date(2025, 10, 1), date(2026, 12, 7)
ROOT = Path.home() / 'WongChoiData' / 'Wong Choi NBA Analysis'
ZONE = ZoneInfo('Australia/Sydney')


def scan(root=ROOT):
    counts = Counter()
    day = START
    while day <= END:
        ds = day.isoformat()
        period = '2025-26' if day < date(2026, 10, 1) else '2026-27'
        counts[period + '_calendar_days'] += 1
        manifests = []
        for path in (root / f'{ds} NBA Analysis' / '_prediction_snapshots').glob('*/manifest.json'):
            try:
                m = json.loads(path.read_text())
                t = datetime.fromisoformat(m['created_at'].replace('Z', '+00:00'))
                if t.tzinfo is None:
                    continue
                local = t.astimezone(ZONE)
                if (m.get('snapshot_role') == 'production' and m.get('target_date') == ds
                        and local.date() == day - timedelta(days=1) and local.hour == 21):
                    manifests.append((t, path, m))
            except (OSError, ValueError, KeyError, TypeError):
                counts['invalid_manifest'] += 1
        if manifests:
            counts[period + '_snapshot_days'] += 1
            _, path, manifest = min(manifests, key=lambda x: x[0])
            for tag in manifest.get('game_tags', []):
                counts[period + '_snapshot_games'] += 1
                package = path.parent / f'nba_game_data_{tag}.json'
                try:
                    obj = json.loads(package.read_text())
                except (OSError, ValueError):
                    counts[period + '_missing_package'] += 1
                    continue
                context = obj.get('minutes_context')
                if isinstance(context, dict) and context.get('status') == 'available' and context.get('teams'):
                    counts[period + '_s2_present_unverified'] += 1
                else:
                    counts[period + '_s2_missing_or_unavailable'] += 1
        day += timedelta(days=1)
    return dict(sorted(counts.items()))


if __name__ == '__main__':
    print(json.dumps(scan(), indent=2))
