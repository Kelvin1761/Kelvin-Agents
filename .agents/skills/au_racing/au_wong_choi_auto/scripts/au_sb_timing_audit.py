"""Read-only timing audit for AU Sportsbet shadow inputs. Does not certify prices."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
import au_benter_stage2 as stage
import au_early_prices
from au_bsp import LOG_ROOT


def timing(pool, disk, cutoff, race, start, evidence, day):
    if start is None:
        return 'missing_start'
    limit = start - timedelta(minutes=10)
    if stage._select_race_snapshot(pool, race, limit) is None:
        return 'no_prerace_score'
    if evidence is None:
        return 'missing_odds_file'
    quote = stage.select_sb_quote(evidence, race_start=start, meeting_day=day)
    if quote is None:
        return 'no_unique_early_quote'
    at = quote['captured_at']
    if stage._select_race_snapshot(disk, race, min(at, limit), strict_lt=cutoff):
        return 'timing_match_only'
    times = [created for created, rows in disk.values() if race in rows]
    if times and min(times) > at:
        return 'score_after_quote'
    return 'no_unique_eligible_score'


def audit(day):
    if day < stage.SB_V2_SWITCH_DAY:
        raise ValueError('Date precedes SB v2')
    root = stage.model_probability.default_root('au')
    odds = au_early_prices.odds_index(root)
    core = stage.model_probability._core()
    catalogue = LOG_ROOT / day / 'catalogue.jsonl'
    entries = [json.loads(line) for line in catalogue.read_bytes().splitlines() if line.strip()]
    counts = Counter()
    meetings = {}
    for folder in stage.model_probability.meeting_list('au', root):
        if folder.name[:10] != day:
            continue
        pool, disk, cutoff = stage._meeting_snapshot_pool(core, folder, datetime.now(timezone.utc))
        venue = re.sub(r'\s+Race\s+\d+.*$', '', folder.name[11:], flags=re.I)
        evidence = stage.load_sb_evidence(odds[folder.name]) if folder.name in odds else None
        races = {}
        for race in sorted({r for _, rows in pool.values() for r in rows}):
            start = stage.sb_race_start(entries, day, venue, race)
            races[race] = timing(pool, disk, cutoff, race, start, evidence, day)
        meetings[folder.name] = races
        counts.update(races.values())
    return {'day': day, 'scored_races': counts, 'meetings': meetings,
            'without_scoring_pool': [name for name, races in meetings.items() if not races]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('day', type=date.fromisoformat)
    print(json.dumps(audit(parser.parse_args().day.isoformat()), indent=2))
