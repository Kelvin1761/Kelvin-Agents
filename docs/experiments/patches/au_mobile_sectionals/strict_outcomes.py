"""Strict event-level RQ outcome audit; exploratory, no real-data default."""
from collections import Counter, defaultdict
from datetime import datetime
import argparse
import hashlib
import hmac
import json
import math
import re
import secrets
import statistics

import prior_outcomes as prior
from rq_split_quality import safe_seconds


def event_quality(tree):
    """All visible runners must be unambiguously official finishers.

    No withdrawal/cancellation field has an independently verified definition.
    Unknown statuses therefore make the event unresolved rather than guessed.
    """
    horses = tree.findall('./Horses/HorseSummary')
    reasons = Counter()
    codes = Counter(h.attrib.get('HorseCode', '') for h in horses)
    ranks = Counter(h.attrib.get('FinalRank', '') for h in horses)
    if len(horses) < 3:
        reasons['fewer_than_three_rows'] += 1
    values = []
    for horse in horses:
        a = horse.attrib
        code, rank = a.get('HorseCode', ''), a.get('FinalRank', '')
        if not re.fullmatch(r'[1-9]\d*', code) or codes[code] != 1:
            reasons['invalid_or_duplicate_code'] += 1
        if not re.fullmatch(r'[1-9]\d?', rank):
            reasons['rank_or_runner_status_unresolved'] += 1
        elif ranks[rank] != 1:
            reasons['duplicate_rank'] += 1
        if a.get('IsFinishTimeOfficial', '').lower() != 'true':
            reasons['finish_status_unresolved'] += 1
        try:
            seconds = safe_seconds(horse.find('./FinishTime').attrib['Time'])
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError('invalid finish')
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            reasons['finish_time_invalid'] += 1
            seconds = None
        if re.fullmatch(r'[1-9]\d?', rank) and seconds is not None:
            values.append((int(rank), seconds))
    for place in ('1','2','3'):
        if ranks[place] != 1:
            reasons['top_three_missing_or_tied'] += 1
    if sorted(rank for rank, _ in values) != list(range(1, len(horses)+1)):
        reasons['rank_sequence_incomplete'] += 1
    values.sort()
    if any(a[1] > b[1] for a, b in zip(values, values[1:])):
        reasons['finish_time_rank_inverted'] += 1
    return not reasons, len(horses), reasons


def strict_pairs(records, quality, secret, counters):
    by_code = defaultdict(list)
    for row in records:
        by_code[row['code']].append(row)
    out = []
    for rs in by_code.values():
        rs.sort(key=lambda r: (r['day'], r['event']))
        days = Counter(r['day'] for r in rs)
        for old, target in zip(rs, rs[1:]):
            counters['adjacent_observed_candidates'] += 1
            if days[old['day']] != 1 or days[target['day']] != 1:
                counters['excluded_same_day_collision'] += 1
                continue
            pair_counts = Counter()
            rows = prior.build_pairs([old,target], pair_counts)
            if not rows:
                counters['excluded_exp49_eligibility'] += 1
                continue
            ok, size, _ = quality[target['event']]
            if not ok:
                counters['excluded_target_event_quality'] += 1
                continue
            row = rows[0]
            if 'prior_markers' in old:
                # EXP-117 is a research-only annotation. Never use the target markers.
                row['prior_markers'] = old['prior_markers']
            # The key is never stored. A random per-run key prevents stable linkage.
            message = json.dumps(target['event'], separators=(',', ':')).encode()
            row['event_cluster_id'] = hmac.new(secret, message, hashlib.sha256).hexdigest()[:32]
            row['target_verified_finishers'] = size
            row['target_label_training_availability'] = 'source_timestamp_unverified'
            counters['paired'] += 1
            out.append(row)
    out.sort(key=lambda r: (r['target_day'], r['event_cluster_id'], json.dumps(r,sort_keys=True)))
    cluster_sizes = Counter(r['event_cluster_id'] for r in out)
    for row in out:
        row['paired_in_target_event'] = cluster_sizes[row['event_cluster_id']]
    counters['target_event_clusters'] = len({r['event_cluster_id'] for r in out})
    counters['target_days'] = len({r['target_day'] for r in out})
    return out


def audit(metadata, source_root, *, expect_capture_sha256=None):
    records, quality, counts = [], {}, Counter()
    def callback(event, tree, captured):
        key = tuple(event['key'])
        ok, size, reasons = event_quality(tree)
        quality[key] = (ok, size, reasons)
        counts['events_seen'] += 1
        counts['events_quality_pass' if ok else 'events_quality_rejected'] += 1
        for reason, value in reasons.items():
            counts['event_rows_'+reason] += value
        records.extend(prior.event_observations(event, tree, captured, Counter()))
    options = {} if expect_capture_sha256 is None else {'expect_capture_sha256':expect_capture_sha256}
    baseline = prior.collect(metadata, source_root, event_callback=callback, **options)
    rows = strict_pairs(records, quality, secrets.token_bytes(32), counts)
    return {'schema':'rq_strict_outcomes_exploratory_v1',
            'source_selection_sha256':baseline['source_selection_sha256'],
            'selection_capture_sha256':baseline.get('selection_capture_sha256'),
            'capture_digest_status':baseline.get('capture_digest_status'),
            'compressed_input_bytes':baseline['compressed_input_bytes'],
            'exp49_counts':baseline['counts'], 'counts':dict(sorted(counts.items())), 'rows':rows,
            'limitations':['Actual next start and full roster not proven.',
                           'Withdrawal/cancellation status unresolved; unknown rows reject event.',
                           'Source capture time is unverified; same-day target off time unknown.',
                           'Target strata are retrospective; individual derived rows can be reidentified.']}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata',required=True)
    p.add_argument('--source-root',required=True)
    p.add_argument('--out',required=True,help='new file in /private/tmp')
    p.add_argument('--expect-capture-sha256',help='compare against a separately retained capture-selection digest')
    a = p.parse_args()
    result = audit(a.metadata, a.source_root, expect_capture_sha256=a.expect_capture_sha256)
    prior.write_isolated(a.out, result)
    print(json.dumps({'counts':result['counts'], 'exp49_counts':result['exp49_counts'],
                      'source_selection_sha256':result['source_selection_sha256'],
                      'selection_capture_sha256':result['selection_capture_sha256'],
                      'capture_digest_status':result['capture_digest_status']}, sort_keys=True))


if __name__ == '__main__':
    main()
