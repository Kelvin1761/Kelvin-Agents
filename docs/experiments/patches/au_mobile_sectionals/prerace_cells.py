"""Aggregate available prior splits, never train on the current field or call them ingested."""
from collections import Counter, defaultdict
from datetime import date, datetime

from parse_mobile import SEG
from split_quality import examine


def _one_horse(records, day, target):
    if not isinstance(records, list):
        return {'invalid_history': 1}
    counts = Counter()
    by_day = defaultdict(list)
    unknown_order = False
    for record in records:
        try:
            when = date.fromisoformat(record['date'])
            if when.isoformat() != record['date']:
                raise ValueError('invalid date')
            if when >= day:
                counts['nonprior_or_invalid'] += 1
                continue
            by_day[when].append(record)
        except (TypeError, ValueError, KeyError):
            counts['nonprior_or_invalid'] += 1
            unknown_order = True
    usable = []
    rank = 0
    for when in sorted(by_day, reverse=True):
        if len(by_day[when]) > 1:
            counts['ambiguous_date'] += 1
        else:
            usable.append((rank, by_day[when][0]))
        rank += len(by_day[when])
    counts['has_prior'] = int(bool(usable))
    if unknown_order:
        counts['order_unverified'] += 1
    for k, run in usable:
        if not isinstance(run.get('split'), dict) or not isinstance(run.get('kmh'), dict):
            counts['unverified_row'] += 1
            continue
        c = examine(run)
        if c['invalid_distance']:
            counts['unverified_row'] += 1
            continue
        d = run['distance']
        flags = [label for label in SEG if c['valid_'+label]]
        seen = {f'cell_{label}' for label in flags}
        for group in ('first', 'middle', 'last'):
            if c[f'exact_{group}_200']:
                seen.add(group)
        if d > 1200:
            seen.add('beyond_source')
        # Exact full-distance coverage on the cell grid. Guessed starts or residual
        # distances are not accepted. This is stricter than observing first and last.
        if d <= 1200 and d % 200 == 0 and c['complete_sum_compared'] and c['complete_sum_within_0_5s']:
            seen.add('whole_grid')
            if d == target:
                seen.add('whole_at_distance')
        if 'first' in seen and 'last' in seen:
            seen.add('both_ends')
        for label in seen:
            counts['any_'+label] = 1
            if not unknown_order and k < 4:
                counts['four_'+label] = 1
            if not unknown_order and k == 0:
                counts['latest_'+label] = 1
    return counts


def summarize(day, roster, pages, *, at_seal):
    """Caller supplied independent schedule and roster. Report timing and denominator separately."""
    from au_lpos_common import valid_prerace_snapshot, venue_key
    from au_racing_engine.stability import distance_m
    if type(at_seal) is not bool or not isinstance(roster, list) or not roster:
        raise ValueError('expected an explicit cutoff and a roster')
    classes = Counter()
    n = Counter()
    by_distance = defaultdict(Counter)
    ref = defaultdict(list)
    event_counts = Counter()
    for p in pages:
        if (not isinstance(p, dict) or p.get('day') != day or type(p.get('race')) is not int
                or type(p.get('event_id')) is not int or p['event_id'] < 1
                or not isinstance(p.get('venue'), str) or not venue_key(p['venue']) or p['race'] < 1):
            classes['malformed_pages'] += 1
            continue
        ref[(venue_key(p['venue']), p['race'])].append(p)
        event_counts[p['event_id']] += 1
    target = date.fromisoformat(day)
    if (target.isoformat() != day or any(not isinstance(r, dict) or not isinstance(r.get('venue'), str)
            or not venue_key(r['venue']) or type(r.get('race')) is not int or r['race'] <= 0
            or type(r.get('event_id')) is not int or r['event_id'] <= 0
            or not isinstance(r.get('rows'), list) or not r['rows']
            or any(not isinstance(r.get(k), datetime) or r[k].utcoffset() is None
                   for k in ('seal_time', 'completed', 'observed', 'jump'))
            for r in roster)):
        raise ValueError('unverified target')
    identities = [(venue_key(r['venue']), r['race']) for r in roster]
    if len(set(identities)) != len(roster) or len({r['event_id'] for r in roster}) != len(roster):
        raise ValueError('duplicate target')
    for race, ident in zip(roster, identities):
        if (race.get('date') != day or race['observed'] < race['completed']
                or not race['seal_time'] <= race['completed'] < race['jump']
                or any(not isinstance(row, dict) or type(row.get('n')) is not int or row['n'] < 1
                       or not isinstance(row.get('name'), str) or not row['name'].strip()
                       for row in race['rows'])):
            raise ValueError('unverified target')
        candidates = ref.get(ident, [])
        classes['races'] += 1
        n['active'] += len(race['rows'])
        d = distance_m(race['distance'])
        group = by_distance[str(d) if 800 <= d <= 4000 else 'unverified']
        group['active'] += len(race['rows'])
        if len(candidates) != 1 or event_counts[race['event_id']] > 1:
            classes['ambiguous_or_missing'] += 1
            continue
        p = candidates[0]
        cutoff = race['seal_time'] if at_seal else min(race['observed'], race['jump'])
        if not valid_prerace_snapshot(p, event_id=race['event_id'], race_day=day,
                                     scored_at=cutoff, jump_at=race['jump']):
            classes['page_unverified_at_cutoff'] += 1
            continue
        index = defaultdict(list)
        page_names = Counter()
        for item in p['runners']:
            if (isinstance(item, dict) and type(item.get('number')) is int
                    and isinstance(item.get('name'), str) and item['name'].strip()):
                index[item['number']].append(item)
                page_names[item['name']] += 1
        numbers = Counter(row['n'] for row in race['rows'])
        names = Counter(row['name'] for row in race['rows'])
        paired = 0
        for row in race['rows']:
            selected = index.get(row['n'], [])
            if (len(selected) != 1 or numbers[row['n']] != 1 or names[row['name']] != 1
                    or selected[0]['name'] != row['name'] or page_names[row['name']] != 1):
                continue
            paired += 1
            values = _one_horse(selected[0].get('runs'), target, d)
            for counts in (n, group):
                counts['matched'] += 1
                counts.update(values)
        classes['all_matched' if paired == len(race['rows']) else 'partial_roster'] += 1
    return {'races': dict(classes), 'runners': dict(n),
            'target_distances': {k: dict(v) for k, v in by_distance.items()}, 'eligibility': False}
