"""Read-only structural inventory of the pinned AU dev replay, never a PIT gate."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
import math
from pathlib import Path

PIN = '344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90'
START, END, WARMUP = '2026-08-05', '2026-11-23', 20


def observed(x):
    if x is None or isinstance(x, bool):
        return False
    if isinstance(x, (int, float)):
        return math.isfinite(x)
    return isinstance(x, str) and bool(x.strip())


def inventory(races):
    c, fields = Counter(), defaultdict(Counter)
    seen, days, eligible_days = set(), set(), set()
    eligible_by_day = Counter()
    for race in races:
        day = race.get('date', '')
        try:
            if not START <= date.fromisoformat(day).isoformat() <= END:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError('date outside pinned dev period')
        key = (day, race.get('meeting'), race.get('race'))
        if not isinstance(key[1], str) or not key[1] or type(key[2]) is not int or key[2] < 1 or key in seen:
            raise ValueError('invalid or duplicate race key')
        seen.add(key)
        days.add(day)
        c['races'] += 1
        rows = race.get('rows')
        if not isinstance(rows, list):
            c['invalid_rows'] += 1
            continue
        c['runners'] += len(rows)
        names = [r.get('name') for r in rows]
        norm = [' '.join(n.casefold().split()) if isinstance(n, str) else '' for n in names]
        nums = [r.get('n') for r in rows]
        field_ok = len(rows) >= 2 and race.get('field') == len(rows)
        names_ok = bool(rows) and all(norm) and len(set(norm)) == len(rows)
        nums_ok = bool(rows) and all(type(n) is int and n > 0 for n in nums) and len(set(nums)) == len(rows)
        c['field_count_matches'] += field_ok
        c['unique_names_in_race'] += names_ok
        c['unique_runner_numbers'] += nums_ok
        c['locally_identifiable_field'] += field_ok and names_ok and nums_ok
        c['explicit_race_id'] += observed(race.get('event_id')) or observed(race.get('race_id'))
        c['explicit_snapshot_time'] += observed(race.get('published_at')) or observed(race.get('captured_at'))
        c['explicit_start_time'] += observed(race.get('start_time')) or observed(race.get('cutoff'))
        c['explicit_seal'] += observed(race.get('snapshot_manifest_sha256'))
        scores = [r.get('ability', r.get('raw')) for r in rows]
        good_scores = len(rows) >= 2 and all(type(v) in (int,float) and math.isfinite(v) for v in scores)
        one_winner = sum(r.get('pos') == 1 for r in rows) == 1
        c['judge_ability_and_unique_winner'] += good_scores and one_winner
        if good_scores and one_winner:
            eligible_days.add(day)
            eligible_by_day[day] += 1
        all_keys = set().union(*(set(r.get('features') or {}) | {k for k in r if k not in ('features','pos','sp','name','n')} for r in rows)) if rows else set()
        for name in all_keys:
            count = 0
            for row in rows:
                value = row.get(name, (row.get('features') or {}).get(name))
                if observed(value):
                    count += 1
                    if type(value) in (int, float):
                        fields[name]['finite_numeric_runners'] += 1
                        fields[name]['numeric_zero_runners'] += value == 0
            fields[name]['observed_runners'] += count
            fields[name]['races_all_observed'] += count == len(rows)
            fields[name]['races_any_observed'] += count > 0
        c['runners_with_official_id'] += sum(any(observed(r.get(k)) for k in ('horse_id','horse_code','HorseCode','runner_id')) for r in rows)
    sorted_eligible = sorted(eligible_days)
    c['days'] = len(days)
    c['judge_input_days'] = len(eligible_days)
    c['judge_warmup_days'] = min(WARMUP, len(sorted_eligible))
    c['judge_post_warmup_days'] = max(0, len(sorted_eligible)-WARMUP)
    c['judge_post_warmup_races'] = sum(eligible_by_day[d] for d in sorted_eligible[WARMUP:])
    c['strict_pit_proven_races'] = 0  # replay contains no independently authenticated evidence chain
    return {'counts': dict(sorted(c.items())), 'fields': {k: dict(sorted(v.items())) for k,v in sorted(fields.items())},
            'limitations': ['Observed values are not evidence of semantic validity or non-default provenance.',
                            'Composite race keys and local names do not establish official identity or full meeting coverage.',
                            'A replay timestamp alone cannot authenticate an immutable pre-start source.']}


def load(path):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError('wrong frozen dev replay')
    return json.loads(raw)['races']


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dev', required=True)
    a = p.parse_args()
    print(json.dumps(inventory(load(a.dev)), indent=2, sort_keys=True))

if __name__ == '__main__':
    main()
