#!/usr/bin/env python3
"""Read-only audit of saved NBA minutes features; never invent lost starter flags.

Historical snapshots stored start_known and the known-only share, but cast an
unknown last-game starter flag to False. Consequently partial histories cannot
be faithfully replayed from these packages: False is ambiguous. This audit
reports what is recoverable, and explicitly marks the requested probability
comparison unavailable until the original per-game flags are recovered.
"""
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
import nba_minutes as minutes  # noqa: E402

DATA = Path.home() / 'WongChoiData/Wong Choi NBA Analysis'


def main():
    days = collections.defaultdict(collections.Counter)
    for folder in sorted(DATA.glob('????-??-?? NBA Analysis')):
        day = folder.name[:10]
        if day < '2026-11-15':
            continue
        for path in sorted(folder.glob('nba_game_data_*.json')):
            try:
                package = json.loads(path.read_text())
                for team in (package.get('minutes_context', {}).get('teams') or {}).values():
                    for f in team.values():
                        known = f.get('start_known')
                        if known is None:
                            days[day]['missing_start_known'] += 1
                            continue
                        expected = min(f.get('games', 0), 5)
                        if known != expected:
                            days[day]['partial_or_unknown'] += 1
                            if not f.get('started_prev'):
                                days[day]['latest_flag_ambiguous'] += 1
                            continue
                        days[day]['complete'] += 1
                        try:
                            before = minutes.feature_vector(f, 0, False)
                            corrected = dict(f, start_share=f['m3_start_share'])
                            after = minutes.feature_vector(corrected, 0, False)
                            days[day]['vector_mismatches'] += before != after
                        except (KeyError, TypeError, ValueError):
                            days[day]['vector_unavailable'] += 1
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                days[day]['package_errors'] += 1
                print(f'{path}: {exc}', file=sys.stderr)
    for day, counts in sorted(days.items()):
        print(day, json.dumps(counts, sort_keys=True))
    print('p_s2/p_final: unavailable: historic latest-starter unknown was stored as false; '
          'source flags and historical published legs must be reconstructed before probability replay.')


if __name__ == '__main__':
    main()
