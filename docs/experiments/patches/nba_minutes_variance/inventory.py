#!/usr/bin/env python3
"""Read only eligible ESPN scoreboard indexes; never open game outcomes.

Conservative US-date boundary: both the index date and the next Sydney date
must be eligible.  Missing indexes are not fetched.  This is an inventory,
not the experiment or evidence of complete player histories.
"""
from collections import Counter
from datetime import date, timedelta
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/nba'), str(ROOT / '.agents/skills/shared_wong_choi')]
import nba_espn_league as espn
import dev_inventory


def eligible(day):
    # EXP-05 reserves the remainder of the 2025-26 season after Feb 8.
    in_window = date(2025, 10, 1) <= day <= date(2026, 2, 8) or date(2026, 10, 1) <= day < dev_inventory.CUTOFF
    return in_window and day.isoformat() not in dev_inventory.NBA_HOLDOUT_DAYS


def main():
    counts = Counter()
    day = date(2025, 10, 1)
    end = dev_inventory.CUTOFF
    ids = set()
    while day < end:
        if not (eligible(day) and eligible(day + timedelta(days=1))):
            day += timedelta(days=1)
            continue
        counts['eligible_us_index_days'] += 1
        path = espn.cache_root() / 'scoreboard' / f'{day.isoformat()}.json'
        events = espn._read(path)  # Existing ESPN cache loader; never invokes network.
        if not isinstance(events, list):
            counts['missing_or_invalid_index_days'] += 1
            day += timedelta(days=1)
            continue
        counts['read_index_days'] += 1
        for event in events:
            if not isinstance(event, dict) or event.get('season_type') != espn.REGULAR_SEASON or event.get('final') is not True:
                continue
            gid = event.get('id')
            if not isinstance(gid, str) or not gid.isdigit():
                counts['invalid_game_ids'] += 1
                continue
            if gid in ids:
                counts['duplicate_game_ids'] += 1
                continue
            ids.add(gid)
            counts['final_regular_game_ids'] += 1
            counts['game_cache_files_present'] += int((espn.cache_root() / 'games' / f'{gid}.json').is_file())
        day += timedelta(days=1)
    print(json.dumps(dict(sorted(counts.items())), indent=2))


if __name__ == '__main__':
    main()
