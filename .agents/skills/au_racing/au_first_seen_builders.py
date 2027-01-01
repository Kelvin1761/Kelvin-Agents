"""Build isolated, cutoff-specific S2 and WinningTime tables from captured observations.

Outputs are research artifacts: neither builder changes the live table or scorer.
A table is valid only for the target date and exact cutoff used to build it.
"""
from collections import defaultdict
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'au_wong_choi_auto' / 'scripts'))
from au_racing_engine import full_time_speed as fts, sb_full_time as s2, winning_time_speed as wt
from au_racing_engine.formguide import lines_with_result
from au_first_seen_query import first_seen_query, normalize_race_date, require_iso_date
from claw_sportsbet_form import clean_run_track


def _visible_lines(db_path, target_date, cutoff, audit):
    """Match each recorded row to its source line; never infer unrecorded history."""
    rows = first_seen_query(db_path, target_date, cutoff, audit=audit)
    cache = {}
    for row in rows:
        version = row['version_id']
        if version not in cache:
            content = row['content']
            text = content.decode('utf-8') if isinstance(content, bytes) else content
            blocks = s2.formguide_blocks(text)
            cache[version] = {name: body for name, body in blocks}
        body = cache[version].get(fts.norm(row['horse']))
        if body is None:
            audit['unmatched_source_rows'] += 1
            continue
        candidates = []
        for line, result in lines_with_result(body):
            m = fts.RUN.match(line)
            if not m:
                continue
            if (m[3], m[2], m[4]) == (normalize_race_date(row['race_date']), str(row['race_number']), str(row['distance'])):
                # The recorded track precedes the renderer's trial/First Start cleanup.
                track = clean_run_track(row['track'])
                rendered = re.sub(r'\*\*\(TRIAL\)\*\*', '', m[1]).strip()
                if track.casefold() == rendered.casefold():
                    candidates.append(line + "\n" + result if result else line)
        if len(set(candidates)) != 1:
            audit['unmatched_source_rows'] += 1
            continue
        yield row, candidates[0]


def build_tables(db_path, target_date, cutoff):
    """Build cutoff tables; WinningTime conflicts retain the earliest-seen value."""
    target_date = require_iso_date(target_date)   # 查詢同 builder 共用同一個 ISO 值
    raw = defaultdict(lambda: {'wt': set(), 'rows': {}, 'going': set(), 'rating': set(),
                               'class': set(), 'first_seen': '9999-99-99'})
    unique = {}
    conflicts = 0
    audit = defaultdict(int)
    for row, line in _visible_lines(db_path, target_date, cutoff, audit):
        body = f"[1] {row['horse']} (1)\n{line}"
        header, _, result = line.partition("\n")
        try:
            run = (None if s2.TRIAL_RE.search(header) or "ResultStatus:NON_STANDARD" in header
                   else wt.parse_run(header, row["horse"], result))
            if run is not None:
                s2.block_runs(body, target_date, raw=raw, first_seen=row['observed_at_utc'])
        except (ValueError, TypeError, OverflowError):
            audit['unparseable_run_rows'] += 1
            continue
        if run is None:
            audit['unparseable_run_rows'] += 1
            continue
        key = (run['track'], run['date'], run['race'], run['distance'])
        previous = unique.get(key)
        if previous and previous['winning_time'] != run['winning_time']:
            conflicts += 1
            continue
        unique.setdefault(key, run)
    events = []
    for key, ev in raw.items():
        if len(ev['wt']) != 1:
            audit['conflict_events'] += 1
            continue
        total = next(iter(ev['wt']))
        if not 8 < key[3] / total < 22:
            audit['implausible_speed_events'] += 1
            continue
        events.append({'key': list(key), 'track': key[0], 'date': key[1], 'distance': key[3],
                       'going': sorted(ev['going'])[0], 'rating': sorted(ev['rating'])[0],
                       'rail': 'unknown', 'class': sorted(ev['class'])[0], 'total': total,
                       'first_seen': ev['first_seen'],
                       'rows': [{'horse': h, 'time': t, 'distance': key[3], 'key': list(key)}
                                for h, t in ev['rows'].items()]})
    events.sort(key=lambda e: e['date'])
    audit['events'] = len(events)
    metadata = {'target_date': target_date, 'cutoff_utc': cutoff.isoformat()}
    return ({**metadata, 'audit': dict(audit), 'events': events},
            {**metadata, 'conflicts': conflicts, 'rows': sorted(unique.values(), key=lambda r: r['date'])})


def write_tables(db_path, target_date, cutoff, output_dir):
    """Write separate research tables; never overwrite live table names."""
    import gzip
    import json

    output_dir = Path(output_dir).resolve()
    production = (Path.home() / 'WongChoiData').resolve()
    if output_dir == production or production in output_dir.parents:
        raise ValueError('production data directory is forbidden')
    s2_payload, wt_payload = build_tables(db_path, target_date, cutoff)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / 'AU_SB_FullTime_FirstSeen.json.gz').write_bytes(
        gzip.compress(json.dumps(s2_payload, ensure_ascii=False).encode('utf-8')))
    (output_dir / 'AU_Speed_Reference_FirstSeen.json').write_text(
        json.dumps(wt_payload, ensure_ascii=False), encoding='utf-8')


def main():
    import argparse
    from datetime import datetime

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--target-date', required=True)
    parser.add_argument('--cutoff-utc', required=True, help='timezone-aware ISO timestamp')
    parser.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    write_tables(args.db, args.target_date, datetime.fromisoformat(args.cutoff_utc), args.output_dir)


if __name__ == '__main__':
    main()
