"""Conservative point-in-time eligibility primitives; no production or data writes.

Caller must establish target roster independently of source pages. Labels refer to
remaining distance at the END of each 200m cell, per parse_mobile.SEG.
"""
from datetime import date, datetime
import math
from parse_mobile import SEG

DEV_START, DEV_END = date(2026, 8, 5), date(2026, 11, 23)


def segments(run):
    """Return exact cells only; no imputation or subtraction from total time."""
    distance = run.get('distance')
    if type(distance) is not int or not 800 <= distance <= 4000:
        return {}
    valid = {}
    for label, (start, end) in SEG.items():
        t, speed = run.get('split', {}).get(label), run.get('kmh', {}).get(label)
        if start > distance or type(t) not in (int, float) or type(speed) not in (int, float):
            continue
        if math.isfinite(t) and math.isfinite(speed) and 30 <= speed <= 85 and abs(t - 720 / speed) <= .07:
            valid[label] = (start, end)
    return valid


def classify(target_date, cutoff, run, fetched_at, *, independently_matched, independent_roster):
    """Return evidence class and exact available first/middle/final cells.

    Times must be timezone-aware. Independent match must identify a unique runner
    and historical event from evidence available before cutoff, not a later page.
    """
    day = date.fromisoformat(target_date)
    if not DEV_START <= day <= DEV_END or not independent_roster:
        raise ValueError('target must belong to the fixed dev roster')
    if not isinstance(cutoff, datetime) or cutoff.utcoffset() is None:
        raise ValueError('cutoff requires timezone')
    cells = segments(run)
    try:
        history_day = date.fromisoformat(run['date'])
    except (KeyError, TypeError, ValueError):
        return 'insufficient_evidence', {}
    d = run.get('distance')
    groups = {'first': [], 'middle': [], 'late': []}
    for label, (start, end) in cells.items():
        if start == d:
            groups['first'].append(label)
        if end == 0:
            groups['late'].append(label)
        # Exact central 200m only; avoid overlapping first and late categories.
        if start + end == d and start != d and end != 0:
            groups['middle'].append(label)
    groups = {k: v for k, v in groups.items() if v}
    if not groups or history_day >= day or not independently_matched:
        return 'insufficient_evidence', groups
    if not isinstance(fetched_at, datetime) or fetched_at.utcoffset() is None:
        return 'insufficient_evidence', groups
    if fetched_at.date() < history_day:
        return 'insufficient_evidence', groups
    return ('before_race_eligible' if fetched_at < cutoff else 'retrospective_proxy'), groups


def audit(dev, root):
    """Read fixed roster first; pages only supply candidate historical observations.

    Naive source times have no verified timezone. Comparing calendar dates is a
    generous upper bound, not proof of availability before the race cutoff.
    """
    import gzip
    import json
    from collections import Counter, defaultdict
    from pathlib import Path
    from ft_rerun_b2 import dev_roster, _norm, venue_key

    roster = dev_roster(Path(dev))
    selected = {k: v for k, v in roster.items() if '2026-11-17' <= k[0] <= '2026-11-23'}
    targets = {(k, n) for k, names in selected.items() for n in names}
    c = Counter(roster_races=len(selected), roster_runners=len(targets))
    pages = []
    for day in sorted({k[0] for k in selected}):
        for path in sorted((Path(root) / day).glob('*.json.gz')):
            with gzip.open(path, 'rt', encoding='utf-8') as f:
                page = json.load(f)
            c['pages'] += 1
            key = (page.get('day'), venue_key(page.get('venue', '')), page.get('race'))
            try:
                fetch = datetime.fromisoformat(page['fetched_at'])
            except (KeyError, TypeError, ValueError):
                c['pages_bad_fetch'] += 1
                continue
            c['page_fetch_before_target_day' if fetch.date() < date.fromisoformat(day) else
              'page_fetch_on_target_day' if fetch.date() == date.fromisoformat(day) else
              'page_fetch_after_target_day'] += 1
            if key[0] != day or key not in selected:
                c['pages_outside_roster'] += 1
                continue
            c['pages_matched_roster'] += 1
            pages.append((key, fetch, page))
    earliest = {}
    target_refs = defaultdict(list)
    for key, fetch, page in pages:
        for runner in page.get('runners', []):
            name = _norm(runner.get('name', ''))
            target = (key, name)
            if target not in targets:
                c['page_runners_outside_roster'] += 1
                continue
            c['page_runners_matched'] += 1
            for run in runner.get('runs', []):
                try:
                    history = date.fromisoformat(run['date'])
                    # Name/date/track/distance is only an upper-bound identity key.
                    ident = (name, history.isoformat(), venue_key(run['track']), int(run['distance']))
                    if not ident[2] or history >= date.fromisoformat(key[0]):
                        c['rows_invalid_or_nonhistorical'] += 1
                        continue
                except (KeyError, TypeError, ValueError):
                    c['rows_invalid_or_nonhistorical'] += 1
                    continue
                c['historical_references'] += 1
                target_refs[target].append((ident, run))
                # A source page can only contribute if its own target is fixed in roster.
                if ident not in earliest or fetch < earliest[ident]:
                    earliest[ident] = fetch
    covered = set()
    for target, refs in target_refs.items():
        cutoff_day = date.fromisoformat(target[0][0])
        for ident, run in refs:
            fetch = earliest[ident]
            if fetch.date() < cutoff_day and fetch.date() >= date.fromisoformat(ident[1]):
                c['earlier_source_reference_upper_bound'] += 1
                covered.add(target)
                available = segments(run)
                for label in available:
                    c['future_observed_cell_upper_bound_' + label] += 1
    c['runners_with_earlier_source_upper_bound'] = len(covered)
    c['references_missing_independent_identity_witness'] = c['historical_references']
    c['references_proven_before_race'] = 0
    return dict(sorted(c.items()))


def main():
    import argparse
    import json
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dev', required=True)
    p.add_argument('--mobile-root', required=True)
    args = p.parse_args()
    print(json.dumps(audit(args.dev, args.mobile_root), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
