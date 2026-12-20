"""Read-only Racing Queensland source-metadata-scoped dev sectional audit."""
import argparse
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from zipfile import ZipFile
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
from au_racing_engine.full_time_speed import parse_xml, seconds

START, END = '2026-08-05', '2026-11-23'
BUDGET = 450 * 1024 * 1024


def sources(path):
    """Stream over mixed bundle without parsing its events; extract sources only."""
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.strip() == '"sources": [':
                break
        else:
            raise ValueError('source metadata missing')
        records, obj = [], None
        for line in f:
            if obj is None and line.strip() == '],':
                return records
            if obj is None and line.strip() == '{':
                obj = [line]
            elif obj is not None:
                obj.append(line)
                if line.strip() in ('},', '}'):
                    obj[-1] = obj[-1].rstrip().rstrip(',')
                    records.append(json.loads(''.join(obj)))
                    obj = None
        raise ValueError('unterminated metadata')


def safe_seconds(value):
    """Validate signed/clock ranges before using the shared seconds parser."""
    if not isinstance(value, str) or not re.fullmatch(r'(?:[0-9]+:)?[0-9]{1,2}:[0-9]{1,2}(?:\.[0-9]+)?', value):
        raise ValueError('invalid clock')
    parts = value.split(':')
    if float(parts[-1]) >= 60 or (len(parts) == 3 and int(parts[-2]) >= 60):
        raise ValueError('clock out of range')
    return seconds(value)


def row_quality(horse):
    c = Counter(horses=1)
    sections = horse.findall('./Sections/SectionSummary')
    try:
        points = [float(s.attrib['CumulatedDistance']) for s in sections]
        splits = [safe_seconds(s.find('SectionTime').attrib['Time']) for s in sections]
        finish = safe_seconds(horse.find('FinishTime').attrib['Time'])
    except (ValueError, KeyError, AttributeError, TypeError):
        c['missing_or_invalid'] += 1
        return c
    if len(points) < 5 or any(not math.isfinite(x) for x in points + splits + [finish]):
        c['missing_or_invalid'] += 1
        return c
    if points != sorted(set(points)) or not 0 < points[0] <= 400 or any(b-a != 200 for a,b in zip(points,points[1:])) or points[-1] <= 800:
        c['distance_grid_invalid'] += 1
        return c
    if any(x <= 0 for x in splits) or finish <= 0:
        c['nonpositive'] += 1
        return c
    c['sum_compared'] += 1
    err = abs(sum(splits) - finish)
    if err > .05:
        c['sum_over_005'] += 1
        return c
    if not 8 < points[-1] / finish < 22:
        c['speed_invalid'] += 1
        return c
    c['valid'] += 1
    c['first_length_' + str(int(points[0]))] += 1
    c['middle_200'] += len(points) - 2
    c['last_200'] += 1
    return c



def verified_events(raw, url, day, counts):
    """One source of truth for ZIP member provenance and shared XML parsing."""
    from io import BytesIO
    from zipfile import BadZipFile
    archive_base = url.rsplit('/', 1)[-1][:-4]
    try:
        with ZipFile(BytesIO(raw)) as z:
            pending = []
            for info in z.infolist():
                if not info.filename.lower().endswith('.xml'):
                    continue
                if not re.fullmatch(re.escape(archive_base) + r'_R[0-9]+\.xml', info.filename, re.I):
                    counts['cross_source_member'] += 1
                    continue
                if info.file_size > 4 * 1024 * 1024:
                    counts['oversize_xml'] += 1
                    continue
                try:
                    with z.open(info) as f:
                        _, root_el = next(ET.iterparse(f, events=('start',)))
                        if root_el.attrib.get('EventDate', '')[:10] != day:
                            counts['date_mismatch'] += 1
                            continue
                    xml = z.read(info)
                    event = parse_xml(xml, url + '#' + info.filename)
                    tree = ET.fromstring(xml)
                except (ValueError, KeyError, TypeError, ET.ParseError, AttributeError, StopIteration, OSError, RuntimeError, BadZipFile):
                    counts['xml_invalid'] += 1
                    continue
                if not event:
                    counts['events_not_accepted_by_shared_parser'] += 1
                    continue
                pending.append((event, tree))
            numbers = Counter(event['key'][2] for event, _ in pending)
            codes = Counter(tree.attrib.get('RaceCode') for _, tree in pending if tree.attrib.get('RaceCode'))
            for event, tree in pending:
                code = tree.attrib.get('RaceCode')
                if numbers[event['key'][2]] > 1 or (code and codes[code] > 1):
                    counts['duplicate_race_identity'] += 1
                else:
                    yield event, tree
    except (BadZipFile, OSError, RuntimeError):
        counts['invalid_zip'] += 1


def audit(metadata, root, dev=None):
    metadata, root = Path(metadata), Path(root)
    if metadata.stat().st_size > BUDGET:
        raise ValueError('I/O budget')
    read = metadata.stat().st_size
    c = Counter(metadata_bytes=read)
    captured_runs = []
    for rec in sources(metadata):
        url, filename = rec.get('url', ''), rec.get('file', '')
        m = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip', url)
        if not m:
            continue
        d = date.fromisoformat(m[1][:4]+'-'+m[1][4:6]+'-'+m[1][6:]).isoformat()
        if not START <= d <= END:
            continue
        if Path(filename).name != filename or not re.fullmatch(r'[0-9a-f]{64}', rec.get('sha256', '')):
            c['invalid_metadata'] += 1
            continue
        p = root / filename
        if not p.is_file():
            c['missing_zip'] += 1
            continue
        size = p.stat().st_size
        read += size
        if read > BUDGET:
            raise ValueError('I/O budget')
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec['sha256']:
            c['hash_mismatch'] += 1
            continue
        c['verified_zips'] += 1
        if rec.get('captured_at'):
            c['zip_with_capture_timestamp'] += 1
        else:
            c['zip_without_capture_timestamp'] += 1
        for event, tree in verified_events(raw, url, d, c):
            c['accepted_events'] += 1
            try:
                captured = datetime.fromisoformat(rec.get('captured_at', ''))
                if captured.utcoffset() is not None:
                    capture_day = captured.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat()
                    captured_runs.extend((row['horse'], d, capture_day) for row in event['rows'])
            except ValueError:
                pass
            counts = Counter()
            for horse in tree.findall('./Horses/HorseSummary'):
                counts.update(row_quality(horse))
            c.update(counts)
            if counts['horses']:
                ratio = counts['valid'] / counts['horses']
                c['events_all_horses_valid' if ratio == 1 else 'events_some_horses_valid' if ratio else 'events_no_horses_valid'] += 1
    if dev is not None:
        from ft_rerun_b2 import dev_roster, _norm
        roster = dev_roster(Path(dev))
        by_name = {}
        for name, event_day, capture_day in captured_runs:
            by_name.setdefault(_norm(name), []).append((event_day, capture_day))
        for (target_day, venue, race), names in roster.items():
            for name in names:
                c['dev_target_horses'] += 1
                if any(event_day < target_day and capture_day < target_day and capture_day >= event_day
                       for event_day, capture_day in by_name.get(_norm(name), [])):
                    c['name_and_earlier_capture_day_upper_bound'] += 1
    c['compressed_bytes_read'] = read
    return dict(sorted(c.items()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata', required=True)
    p.add_argument('--source-root', required=True)
    p.add_argument('--dev', required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.metadata, a.source_root, a.dev), indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
