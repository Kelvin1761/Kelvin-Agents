"""Development-only day-lagged class-drop probability diagnostics."""
from collections import defaultdict
import math

import handicap

PRIOR = 25.0
LOW, HIGH = 2 / 3, 1.5


def _drop(event, runner):
    prev = runner.get('prev')
    return (event['grade'] is not None and prev is not None
            and prev.get('grade') is not None and event['grade'] > prev['grade'])


def _two_drops(runner):
    previous, older = runner.get('prev'), runner.get('prev2')
    ratings = (runner.get('rating'), previous.get('rating') if previous else None,
               older.get('rating') if older else None)
    if any(x is None for x in ratings):
        return None
    return ratings[0] < ratings[1] < ratings[2]


def _factor(pair):
    wins, expected = pair
    return max(LOW, min(HIGH, (wins + PRIOR) / (expected + PRIOR)))


def _leader(probabilities):
    highest = max(probabilities)
    winners = [i for i, p in enumerate(probabilities) if p == highest]
    return winners[0] if len(winners) == 1 else None


def _empty():
    return {'races': 0, 'baseline_logloss': 0.0, 'a_logloss': 0.0, 'b_logloss': 0.0,
            'baseline_brier': 0.0, 'a_brier': 0.0, 'b_brier': 0.0,
            'leader_comparable_a': 0, 'leader_changed_a': 0,
            'leader_comparable_b': 0, 'leader_changed_b': 0,
            'leader_hit_baseline': 0, 'leader_hit_a': 0, 'leader_hit_b': 0,
            'leader_ties_baseline': 0, 'leader_ties_a': 0, 'leader_ties_b': 0}


def analyse(events):
    ordered = handicap._validate(events)
    pool_a = [0, 0.0]
    pool_b = {'two_drops': [0, 0.0], 'other': [0, 0.0]}
    days = {}
    periods = defaultdict(_empty)
    evidence = defaultdict(int)
    i = 0
    while i < len(ordered):
        day = ordered[i]['date']
        j = i
        while j < len(ordered) and ordered[j]['date'] == day:
            j += 1
        updates = []
        for race in ordered[i:j]:
            runners = race['runners']
            probabilities = [r['p'] for r in runners]
            evidence['races'] += 1
            if any(p is None for p in probabilities):
                evidence['missing_probability'] += 1
                continue
            total = sum(probabilities)
            if abs(total - 1.0) > 1e-6:
                evidence['invalid_probability_sum'] += 1
                continue
            winners = [k for k, r in enumerate(runners) if r['finish'] == 1]
            if len(winners) != 1:
                evidence['nonunique_winner'] += 1
                continue
            drops = [_drop(race, r) for r in runners]
            if not any(drops):
                evidence['no_confirmed_class_drop'] += 1
                continue
            baseline = [p / total for p in probabilities]
            pool_names = []
            for r, drop in zip(runners, drops):
                two = _two_drops(r) if drop else None
                if drop and two is None:
                    evidence['drop_unknown_rating_sequence'] += 1
                pool_names.append('two_drops' if two is True else 'other')
            adjusted_a = [p * _factor(pool_a) if drop else p
                          for p, drop in zip(baseline, drops)]
            adjusted_b = [p * _factor(pool_b[group]) if drop else p
                          for p, drop, group in zip(baseline, drops, pool_names)]
            a_total, b_total = sum(adjusted_a), sum(adjusted_b)
            a = [x / a_total for x in adjusted_a]
            b = [x / b_total for x in adjusted_b]
            winner = winners[0]
            losses = [-math.log(x[winner]) for x in (baseline, a, b)]
            briers = [sum((p - (i == winner)) ** 2 for i, p in enumerate(x))
                      for x in (baseline, a, b)]
            leaders = [_leader(x) for x in (baseline, a, b)]
            daily = days.setdefault(day, [0, 0.0, 0.0, 0, 0.0, 0.0])
            daily[0] += 1
            daily[1] += losses[0]
            daily[2] += losses[1]
            daily[3] += 1
            daily[4] += losses[0]
            daily[5] += losses[2]
            for key in ('overall', handicap._season(day)):
                group = periods[key]
                group['races'] += 1
                for prefix, loss, brier, leader in zip(('baseline', 'a', 'b'), losses, briers, leaders):
                    group[prefix + '_logloss'] += loss
                    group[prefix + '_brier'] += brier
                    group['leader_ties_' + prefix] += leader is None
                    group['leader_hit_' + prefix] += leader is not None and leader == winner
                for ix, prefix in ((1, 'a'), (2, 'b')):
                    if leaders[0] is not None and leaders[ix] is not None:
                        group['leader_comparable_' + prefix] += 1
                        group['leader_changed_' + prefix] += leaders[0] != leaders[ix]
            evidence['eligible_races'] += 1
            for idx, (drop, group) in enumerate(zip(drops, pool_names)):
                if drop:
                    updates.append((group, int(idx == winner), baseline[idx]))
        # All the day's predictions see exactly the same prior pools.
        for group, wins, expected in updates:
            for pool in (pool_a, pool_b[group]):
                pool[0] += wins
                pool[1] += expected
        i = j
    return {'research_only': True, 'daily': dict(sorted(days.items())),
            'periods': dict(sorted(periods.items())), 'evidence': dict(sorted(evidence.items())),
            'rules': {'a': 'one prior-day class-drop pool',
                      'b': 'prior-day class drops split by two rating drops; unknown in other',
                      'factor': '(past_wins+25)/(past_expected+25), clipped to [2/3,1.5]',
                      'score': 'normalize full field; one-winner logloss and multiclass Brier',
                      'population': 'complete normalized field, one winner, at least one confirmed class drop'},
            'limitations': ['no intent inference', 'no point-in-time source verification',
                            'unknown rating sequence included in other pool',
                            'dead heats excluded', 'no model promotion']}
