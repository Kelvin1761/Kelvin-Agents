"""RQ dev-only exact remaining-distance segment repeatability; no scores."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'au_mobile_sectionals'))
from geometry import intervals
from rq_split_quality import START, END, BUDGET, sources, verified_events
from rq_split_history import relative_field
from rq_early_repeat import _read_pairs


def grid_event(event, tree):
    """Return a per-code relative speed for each exact 200m to-finish grid."""
    horses = tree.findall('./Horses/HorseSummary')
    code_counts = Counter(h.attrib.get('HorseCode') for h in horses if h.attrib.get('HorseCode'))
    allowed = {code for _, code, _ in relative_field(horses) if code and code_counts[code] == 1}
    fields = defaultdict(dict)
    dist = event['distance']
    for h in horses:
        code = h.attrib.get('HorseCode')
        if code not in allowed:
            continue
        for section in intervals(h) or []:
            if section['length_m'] != 200:
                continue
            a, b = dist-section['start_m'], dist-section['end_m']
            if not 0 <= b < a <= dist:
                continue
            fields[(int(a),int(b))][code] = section['speed_m_per_s']
    out = defaultdict(dict)
    for grid, obs in fields.items():
        if len(obs) < 3:
            continue
        mean = sum(obs.values())/len(obs)
        for code, speed in obs.items():
            out[code][grid] = speed/mean - 1
    return dict(out)


def summarize(pairs, event_grids):
    observed = set()
    for codes in event_grids.values():
        for grids in codes.values():
            observed.update(grids)
    out = []
    for grid in sorted(observed, reverse=True):
        sample = []
        for code, old, new in pairs:
            a = event_grids.get(tuple(old['event']), {}).get(code, {}).get(grid)
            b = event_grids.get(tuple(new['event']), {}).get(code, {}).get(grid)
            if a is not None and b is not None:
                sample.append((code, new['day'], a, b))
        xs, ys = [x[2] for x in sample], [x[3] for x in sample]
        if xs:
            mx, my = sum(xs)/len(xs), sum(ys)/len(ys)
            vx = sum((x-mx)**2 for x in xs)
            vy = sum((y-my)**2 for y in ys)
            correlation = sum((x-mx)*(y-my) for x,y in zip(xs,ys))/math.sqrt(vx*vy) if vx and vy else None
            mad = sum(abs(x-y) for x,y in zip(xs,ys))/len(xs)
        else:
            correlation = mad = None
        out.append({'start_remaining_m':grid[0], 'end_remaining_m':grid[1],
                    'pairs':len(sample), 'missing_pairs':len(pairs)-len(sample),
                    'horses':len({x[0] for x in sample}), 'next_days':len({x[1] for x in sample}),
                    'correlation':correlation, 'mean_absolute_difference':mad})
    return out


def audit(metadata, root):
    metadata, root = Path(metadata), Path(root)
    before = metadata.stat()
    paired, original, first_read = _read_pairs(metadata, root)
    wanted = {tuple(r['event']) for _, a,b in paired for r in (a,b)}
    counts = Counter()
    grids = {}
    read = first_read + metadata.stat().st_size
    for record in sources(metadata):
        url, name = record.get('url',''), record.get('file','')
        m = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip', url)
        if not m:
            continue
        day = m[1][:4]+'-'+m[1][4:6]+'-'+m[1][6:]
        if not START <= day <= END:
            continue
        if Path(name).name != name or not re.fullmatch(r'[0-9a-f]{64}',record.get('sha256','')):
            counts['bad_metadata'] += 1
            continue
        path = root / name
        if not path.is_file():
            counts['missing_zip'] += 1
            continue
        read += path.stat().st_size
        if read > BUDGET:
            raise ValueError('I/O budget')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != record['sha256']:
            counts['hash_mismatch'] += 1
            continue
        counts['verified_zips'] += 1
        for event, tree in verified_events(raw, url, day, counts):
            key = tuple(event['key'])
            if key in wanted:
                if key in grids:
                    raise ValueError('ambiguous duplicate event across source ZIPs')
                grids[key] = grid_event(event, tree)
    after = metadata.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('metadata changed during scan')
    missing = len(wanted - set(grids))
    return {'original_pair_counts':dict(sorted(original.items())), 'wanted_events':len(wanted),
            'events_loaded':len(grids), 'missing_events':missing, 'second_scan_counts':dict(sorted(counts.items())),
            'input_bytes':read, 'expected_original_population':len(paired)==105 and original['horses']==102 and original['next_days']==18,
            'grid':summarize(paired,grids)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata',required=True)
    p.add_argument('--source-root',required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.metadata,a.source_root),indent=2,sort_keys=True))

if __name__ == '__main__':
    main()
