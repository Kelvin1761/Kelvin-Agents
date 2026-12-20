"""Research-only historical RQ section coverage; no target outcomes are used."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from rq_split_quality import START, END, BUDGET, sources, row_quality, safe_seconds, verified_events
from ft_rerun_b2 import dev_roster, _norm


def stage_metrics(horse):
    """First actual length, middle excludes first/last, final 200m; speed m/s."""
    if not row_quality(horse)['valid']:
        return None
    sections = horse.findall('./Sections/SectionSummary')
    p = [float(x.attrib['CumulatedDistance']) for x in sections]
    t = [safe_seconds(x.find('SectionTime').attrib['Time']) for x in sections]
    # Sum lengths / sum time is distance-weighted speed, not mean segment speeds.
    return (p[0] / t[0], (p[-2] - p[0]) / sum(t[1:-1]), 200 / t[-1])


def relative_field(horses):
    """Same-event arithmetic mean speed baseline; ambiguous names excluded entirely."""
    names = Counter(_norm(h.attrib.get('Name', '')) for h in horses)
    records = []
    for h in horses:
        name = _norm(h.attrib.get('Name', ''))
        v = stage_metrics(h)
        if not name or names[name] != 1 or v is None:
            continue
        records.append((name, h.attrib.get('HorseCode') or None, v))
    if len(records) < 3:
        return []
    means = [sum(r[2][i] for r in records) / len(records) for i in range(3)]
    return [(name, code, tuple(value / mean - 1 for value, mean in zip(v, means))) for name, code, v in records]


def available_before(row, target_day):
    event_day, capture_day = row[0], row[1]
    return event_day < target_day and capture_day is not None and event_day <= capture_day < target_day


def verified_identity(target_code, source_code, evidence_time, cutoff, *, seal_verified, scope_verified):
    """Contract only: caller independently verifies seal and target event scope."""
    if not seal_verified or not scope_verified:
        return False
    if not isinstance(target_code, str) or not target_code.strip() or target_code != source_code:
        return False
    if not isinstance(evidence_time, datetime) or not isinstance(cutoff, datetime):
        return False
    if evidence_time.utcoffset() is None or cutoff.utcoffset() is None:
        return False
    return evidence_time < cutoff


def audit(metadata, root, dev, include_records=False):
    metadata, root = Path(metadata), Path(root)
    roster = dev_roster(Path(dev))
    c = Counter(targets=sum(len(v) for v in roster.values()))
    read = metadata.stat().st_size + Path(dev).stat().st_size
    if read > BUDGET:
        raise ValueError('read budget')
    history = defaultdict(list)
    for source in sources(metadata):
        url, filename = source.get('url', ''), source.get('file', '')
        match = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip', url)
        if not match:
            continue
        raw_day = match[1]
        day = raw_day[:4]+'-'+raw_day[4:6]+'-'+raw_day[6:]
        if not START <= day <= END:
            continue
        if Path(filename).name != filename or not re.fullmatch(r'[0-9a-f]{64}', source.get('sha256', '')):
            c['bad_source_metadata'] += 1
            continue
        p = root / filename
        if not p.is_file():
            c['missing_zip'] += 1
            continue
        read += p.stat().st_size
        if read > BUDGET:
            raise ValueError('read budget')
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source['sha256']:
            c['bad_hash'] += 1
            continue
        c['zips'] += 1
        try:
            captured = datetime.fromisoformat(source.get('captured_at', ''))
            capture_day = captured.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() if captured.utcoffset() is not None else None
        except ValueError:
            capture_day = None
        if capture_day is None:
            c['zip_without_timed_capture'] += 1
        for event, root_el in verified_events(raw, url, day, c):
            c['events'] += 1
            horses = root_el.findall('./Horses/HorseSummary')
            c['source_horses'] += len(horses)
            c['source_valid_horses'] += sum(bool(row_quality(h)['valid']) for h in horses)
            name_count = Counter(_norm(h.attrib.get('Name', '')) for h in horses)
            c['within_race_duplicate_names'] += sum(n for name, n in name_count.items() if name and n > 1)
            records = relative_field(horses)
            c['normalised_records'] += len(records)
            for name, code, values in records:
                c['source_records_with_id'] += bool(code)
                history[name].append((day, capture_day, code, event['key'], values))
    # Any normalized name with multiple distinct official codes is ambiguous globally.
    ambiguous = {n for n, rows in history.items() if len({r[2] for r in rows if r[2]}) > 1}
    c['names_with_distinct_source_ids'] = len(ambiguous)
    # Same horse and event date in more than one event is not an unambiguous past run.
    day_keys = {n: Counter(r[0] for r in rows) for n, rows in history.items()}
    target_counts = Counter((day, _norm(name)) for (day, _, _), names in roster.items() for name in names)
    out = []
    for (day, track, race), names in roster.items():
        for name in sorted(names):
            key = _norm(name)
            past = [r for r in history.get(key, ()) if available_before(r, day)]
            if past:
                c['name_and_timestamp_upper_bound_targets'] += 1
            if target_counts[(day, key)] != 1:
                if past:
                    c['upper_bound_rejected_duplicate_target_day'] += 1
                continue
            if len({r[2] for r in past if r[2]}) > 1:
                if past:
                    c['upper_bound_rejected_name_collision'] += 1
                continue
            past_day_counts = Counter(r[0] for r in past)
            past = [r for r in past if past_day_counts[r[0]] == 1]
            if past:
                c['collision_filtered_name_only_targets'] += 1
                # Research variables exist only in memory; latest source race, never target outcome.
                chosen = max(past, key=lambda r: r[0])
                if include_records:
                    out.append({'date': day, 'track': track, 'race': race, 'name': name,
                                'source_date': chosen[0], 'source_capture_sydney_date': chosen[1],
                                'identity': 'unverified_name_only', 'first_relative': chosen[4][0],
                                'middle_relative': chosen[4][1], 'late_relative': chosen[4][2]})
    c['verified_identity_targets'] = 0  # fixed roster supplies names but no official ID
    c['input_bytes'] = read
    result = dict(sorted(c.items()))
    if include_records:
        result['research_records'] = out
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata', required=True)
    p.add_argument('--source-root', required=True)
    p.add_argument('--dev', required=True)
    p.add_argument('--include-records', action='store_true', help='include unverified research variables on stdout')
    a = p.parse_args()
    print(json.dumps(audit(a.metadata, a.source_root, a.dev, a.include_records), indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
