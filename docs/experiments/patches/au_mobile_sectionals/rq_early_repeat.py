"""Descriptive repeatability for official-code RQ dev events only."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from rq_split_quality import START, END, BUDGET, sources, verified_events
from rq_split_history import relative_field


def pairs(records):
    """Next observed event per code, with ambiguity and chronology gates."""
    grouped = defaultdict(list)
    for r in records:
        if r.get('code'):
            grouped[r['code']].append(r)
    c = Counter()
    out = []
    for code, rows in grouped.items():
        rows.sort(key=lambda x: (x['day'], x['event']))
        day_counts = Counter(r['day'] for r in rows)
        for old, new in zip(rows, rows[1:]):
            c['adjacent_observed_pairs'] += 1
            if day_counts[old['day']] != 1 or day_counts[new['day']] != 1:
                c['same_day_collision'] += 1
                continue
            capture = old.get('capture_day')
            if not capture or not old['day'] <= capture < new['day']:
                c['capture_not_prior'] += 1
                continue
            if old['track'] != new['track'] or old['distance'] != new['distance'] or old['first_length'] != new['first_length']:
                c['different_track_distance_or_first'] += 1
                continue
            out.append((code, old, new))
    c['pairs'] = len(out)
    c['horses'] = len({x[0] for x in out})
    c['previous_days'] = len({x[1]['day'] for x in out})
    c['next_days'] = len({x[2]['day'] for x in out})
    return out, c


def describe(paired):
    out = {}
    for i, stage in enumerate(('first', 'middle', 'late')):
        xs, ys = [p[1]['values'][i] for p in paired], [p[2]['values'][i] for p in paired]
        if not xs:
            out[stage] = {'n': 0, 'correlation': None, 'mean_absolute_difference': None}
            continue
        a, b = sum(xs)/len(xs), sum(ys)/len(ys)
        xx, yy = sum((x-a)**2 for x in xs), sum((y-b)**2 for y in ys)
        corr = sum((x-a)*(y-b) for x,y in zip(xs,ys)) / math.sqrt(xx*yy) if xx and yy else None
        out[stage] = {'n': len(xs), 'correlation': corr,
                      'mean_absolute_difference': sum(abs(x-y) for x,y in zip(xs,ys))/len(xs)}
    return out


def _read_pairs(metadata, root):
    metadata, root = Path(metadata), Path(root)
    read = metadata.stat().st_size
    if read > BUDGET:
        raise ValueError('budget')
    c = Counter()
    records = []
    for rec in sources(metadata):
        url, filename = rec.get('url',''), rec.get('file','')
        m = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip', url)
        if not m:
            continue
        day = m[1][:4]+'-'+m[1][4:6]+'-'+m[1][6:]
        if not START <= day <= END:
            continue
        if Path(filename).name != filename or not re.fullmatch(r'[0-9a-f]{64}', rec.get('sha256','')):
            c['bad_metadata'] += 1
            continue
        p = root / filename
        if not p.is_file():
            c['missing_zip'] += 1
            continue
        read += p.stat().st_size
        if read > BUDGET:
            raise ValueError('budget')
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec['sha256']:
            c['hash_mismatch'] += 1
            continue
        c['verified_zips'] += 1
        try:
            t = datetime.fromisoformat(rec.get('captured_at',''))
            cap = t.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() if t.utcoffset() is not None else None
        except (ValueError, TypeError, OverflowError):
            cap = None
        for event, tree in verified_events(raw, url, day, c):
            c['events'] += 1
            horses = tree.findall('./Horses/HorseSummary')
            code_counts = Counter(h.attrib.get('HorseCode') for h in horses if h.attrib.get('HorseCode'))
            values = relative_field(horses)
            by_code = {h.attrib.get('HorseCode'): h for h in horses if h.attrib.get('HorseCode') and code_counts[h.attrib.get('HorseCode')] == 1}
            for name, code, vals in values:
                if not code or code not in by_code:
                    c['missing_or_duplicate_code'] += 1
                    continue
                h = by_code[code]
                first = float(h.find('./Sections/SectionSummary').attrib['CumulatedDistance'])
                records.append({'code': code, 'day': day, 'capture_day': cap,
                                'event': tuple(event['key']), 'track': event['track'],
                                'distance': event['distance'], 'first_length': first, 'values': vals})
    c['valid_records'] = len(records)
    matched, pair_counts = pairs(records)
    c.update(pair_counts)
    return matched, c, read


def audit(metadata, root):
    matched, c, read = _read_pairs(metadata, root)
    strata = defaultdict(list)
    for pair in matched:
        r = pair[1]
        strata[(r['track'], r['distance'], r['first_length'])].append(pair)
    c['strata'] = len(strata)
    return {'counts': dict(sorted(c.items())), 'input_bytes': read,
            'pooled_descriptive': describe(matched),
            'strata_with_at_least_5_pairs': [{'track': k[0], 'distance': k[1], 'first_length': k[2],
                                               'metrics': describe(v)} for k,v in sorted(strata.items()) if len(v) >= 5]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata', required=True)
    p.add_argument('--source-root', required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.metadata, a.source_root), indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
