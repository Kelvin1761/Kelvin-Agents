"""Exploratory RQ prior-stage/next-observed outcome extraction; dev-only.

Output contains derived observations only. Source dates/identity are not a
proof of actual-next-start coverage or an independently sealed PIT history.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
from zoneinfo import ZoneInfo

from rq_split_quality import START, END, BUDGET, sources, verified_events, safe_seconds
from rq_split_history import relative_field

ZONE = ZoneInfo('Australia/Sydney')


def captured_at(value):
    try:
        at = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return at.astimezone(timezone.utc) if at.utcoffset() is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def event_observations(event, tree, captured, counters):
    """Collect all numeric-code observations; ambiguous entries become barriers."""
    horses = tree.findall('./Horses/HorseSummary')
    code_counts = Counter(h.attrib.get('HorseCode') for h in horses)
    ranks = Counter(h.attrib.get('FinalRank') for h in horses)
    stage = {code: values for _, code, values in relative_field(horses) if code and code_counts[code] == 1}
    finishers = {}
    for h in horses:
        code, rank = h.attrib.get('HorseCode',''), h.attrib.get('FinalRank','')
        if not re.fullmatch(r'[1-9]\d*',code):
            counters['missing_or_invalid_code_rows'] += 1
            continue
        if code_counts[code] != 1:
            counters['duplicate_code_rows'] += 1
            continue
        if not re.fullmatch(r'[1-9]\d?',rank):
            counters['rank_missing_or_invalid_rows'] += 1
            continue
        if ranks[rank] != 1:
            counters['rank_tied_or_duplicate_rows'] += 1
            continue
        if int(rank) > len(horses):
            counters['rank_outside_observed_field_rows'] += 1
            continue
        if h.attrib.get('IsFinishTimeOfficial','').lower() != 'true':
            counters['finish_unofficial_or_unknown_rows'] += 1
            continue
        try:
            finish = safe_seconds(h.find('./FinishTime').attrib['Time'])
            if not math.isfinite(finish) or finish <= 0:
                raise ValueError('nonpositive finish')
        except (AttributeError,KeyError,TypeError,ValueError,OverflowError):
            counters['finish_missing_or_invalid_rows'] += 1
            continue
        finishers[code] = (int(rank), finish)
    median = statistics.median(v[1] for v in finishers.values()) if len(finishers) >= 3 else None
    if median is None:
        counters['event_insufficient_official_finishers'] += 1
    out = []
    for h in horses:
        code = h.attrib.get('HorseCode','')
        if not re.fullmatch(r'[1-9]\d*',code):
            continue
        ambiguous = code_counts[code] != 1
        values = stage.get(code) if not ambiguous else None
        finish = finishers.get(code)
        outcome = {'rank':finish[0], 'relative_time':finish[1]/median-1} if finish and median else None
        first_length = None
        if values is not None:
            try:
                first_length = float(h.find('./Sections/SectionSummary').attrib['CumulatedDistance'])
            except (AttributeError,KeyError,ValueError,TypeError):
                values = None
        out.append({'code':code, 'event':tuple(event['key']), 'day':event['date'],
                    'track':event['track'], 'distance':event['distance'], 'going':event.get('going'),
                    'captured':captured, 'ambiguous':ambiguous, 'stage':values,
                    'first_length':first_length, 'outcome':outcome})
    return out


def build_pairs(records, counters):
    by_code = defaultdict(list)
    for r in records:
        by_code[r['code']].append(r)
    derived = []
    paired_codes, paired_days = set(), set()
    for code, rs in by_code.items():
        rs.sort(key=lambda r:(r['day'],r['event']))
        per_day = Counter(r['day'] for r in rs)
        for old, new in zip(rs,rs[1:]):
            counters['adjacent_observed_candidates'] += 1
            if old['ambiguous'] or new['ambiguous'] or per_day[old['day']] != 1 or per_day[new['day']] != 1:
                counters['excluded_ambiguous_same_day_or_code'] += 1
                continue
            if old['stage'] is None:
                counters['excluded_missing_prior_stage'] += 1
                continue
            if old['captured'] is None:
                counters['excluded_prior_capture_missing'] += 1
                continue
            if new['captured'] is None:
                counters['excluded_target_capture_missing'] += 1
                continue
            old_capture_day = old['captured'].astimezone(ZONE).date()
            target_capture_day = new['captured'].astimezone(ZONE).date()
            old_day, target_day = date.fromisoformat(old['day']),date.fromisoformat(new['day'])
            if not old_day <= old_capture_day < target_day or target_capture_day < target_day:
                counters['excluded_capture_chronology'] += 1
                continue
            if new['outcome'] is None:
                counters['excluded_target_outcome_unverified'] += 1
                continue
            prior = old['outcome'] or {}
            rank = new['outcome']['rank']
            derived.append({'target_day':new['day'],
                            'prior_source_capture_utc':old['captured'].isoformat(),
                            'target_outcome_capture_utc':new['captured'].isoformat(),
                            'days_between':(target_day-old_day).days,
                            'same_track':old['track'] == new['track'],
                            'prior_distance_m':old['distance'], 'target_distance_m':new['distance'],
                            'prior_first_length_m':old['first_length'],
                            'prior_first_relative':old['stage'][0], 'prior_middle_relative':old['stage'][1],
                            'prior_late_relative':old['stage'][2],
                            'prior_rank':prior.get('rank'), 'prior_relative_time':prior.get('relative_time'),
                            'target_top2':rank <= 2, 'target_top3':rank <= 3,
                            'target_relative_time':new['outcome']['relative_time']})
            counters['paired'] += 1
            counters['paired_same_track'] += old['track'] == new['track']
            counters['paired_same_distance'] += old['distance'] == new['distance']
            counters['paired_prior_baseline_available'] += old['outcome'] is not None
            counters['paired_target_capture_same_day_unverified'] += target_capture_day == target_day
            paired_codes.add(code)
            paired_days.add(new['day'])
    counters['paired_unique_horses'] = len(paired_codes)
    counters['paired_target_days'] = len(paired_days)
    derived.sort(key=lambda r:(r['target_day'],json.dumps(r,sort_keys=True)))
    return derived


def collect(metadata, root, event_callback=None, *, expect_capture_sha256=None):
    if expect_capture_sha256 is not None and not re.fullmatch(r'[0-9a-f]{64}', expect_capture_sha256):
        raise ValueError('invalid expected capture digest')
    metadata, root = Path(metadata), Path(root)
    start_stat = metadata.stat()
    read = start_stat.st_size
    if read > BUDGET: raise ValueError('I/O budget exceeded')
    records, counts, chosen, capture_selection = [],Counter(),[],[]
    seen_events, seen_sources = set(), set()
    for rec in sources(metadata):
        url, name = rec.get('url',''),rec.get('file','')
        match = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip',url)
        if not match:
            continue
        raw_day = match[1]
        day = raw_day[:4]+'-'+raw_day[4:6]+'-'+raw_day[6:]
        if not START <= day <= END:
            continue
        digest = rec.get('sha256','')
        if Path(name).name != name or not re.fullmatch(r'[0-9a-f]{64}',digest):
            raise ValueError('invalid source metadata')
        source_key = (day, name, digest)
        if source_key in seen_sources:
            raise ValueError('duplicate source metadata')
        seen_sources.add(source_key)
        path = root/name
        if path.is_symlink() or not path.is_file():
            raise ValueError('dev source missing')
        read += path.stat().st_size
        if read > BUDGET: raise ValueError('I/O budget exceeded')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('source digest mismatch')
        chosen.append((day,name,digest))
        capture_selection.append([day, name, digest, url,
                                  {'present': 'captured_at' in rec, 'value': rec.get('captured_at')}])
        counts['verified_zips'] += 1
        capture = captured_at(rec.get('captured_at'))
        if capture is None: counts['zips_without_capture_time'] += 1
        for event,tree in verified_events(raw,url,day,counts):
            key = tuple(event['key'])
            if key in seen_events:
                raise ValueError('duplicate event across sources')
            seen_events.add(key)
            counts['accepted_events'] += 1
            records.extend(event_observations(event,tree,capture,counts))
            if event_callback is not None:
                event_callback(event, tree, capture)
    end_stat = metadata.stat()
    if (start_stat.st_ino,start_stat.st_size,start_stat.st_mtime_ns) != (end_stat.st_ino,end_stat.st_size,end_stat.st_mtime_ns):
        raise ValueError('metadata changed')
    if len(chosen) != 118:
        raise ValueError('expected 118 verified development sources')
    capture_bytes = json.dumps(sorted(capture_selection, key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':'))),
                               sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    capture_digest = hashlib.sha256(capture_bytes).hexdigest()
    if expect_capture_sha256 is not None and capture_digest != expect_capture_sha256:
        raise ValueError('capture selection digest mismatch')
    rows = build_pairs(records,counts)
    return {'schema':'rq_prior_outcomes_exploratory_v1',
            'source_selection_sha256':hashlib.sha256(json.dumps(sorted(chosen),separators=(',',':')).encode()).hexdigest(),
            'selection_capture_sha256':capture_digest,
            'capture_digest_status':'matched_expected' if expect_capture_sha256 is not None else 'measured_unverified',
            'compressed_input_bytes':read,'counts':dict(sorted(counts.items())), 'rows':rows,
            'limitations':['Next observed accepted RQ event, not proven next actual start.',
                           'Source capture metadata and same-code identity are not independent PIT attestation.',
                           'Target track and distance are retrospective strata, not proven prerace inputs.',
                           'Same-day target capture cannot be independently ordered against the off.',
                           'Target labels must only enter training after target outcome capture.']}


def write_isolated(path, payload):
    path = Path(path)
    root = Path('/private/tmp').resolve()
    parent = path.parent.resolve(strict=True)
    if not parent.is_relative_to(root) or path.name in ('','.','..'):
        raise ValueError('output must be inside /private/tmp')
    target = parent/path.name
    flags = os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0)
    fd = os.open(target,flags,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(payload,f,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata',required=True)
    p.add_argument('--source-root',required=True)
    p.add_argument('--out',required=True,help='new file under /private/tmp')
    p.add_argument('--expect-capture-sha256',help='compare against a separately retained capture-selection digest')
    a=p.parse_args()
    result=collect(a.metadata,a.source_root,expect_capture_sha256=a.expect_capture_sha256)
    write_isolated(a.out,result)
    print(json.dumps({'counts':result['counts'],'source_selection_sha256':result['source_selection_sha256'],
                      'selection_capture_sha256':result['selection_capture_sha256'],'capture_digest_status':result['capture_digest_status'],
                      'compressed_input_bytes':result['compressed_input_bytes']},sort_keys=True))

if __name__=='__main__':
    main()
