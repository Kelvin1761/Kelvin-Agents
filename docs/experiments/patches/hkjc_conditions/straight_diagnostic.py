"""Descriptive full-day HK dev top-rank calibration by common strata.

No model fitting, odds, ticket selection or production actions. The replay is
retrospective; source availability at decision time is not independently proved.
"""
from collections import Counter, defaultdict
from datetime import date
import json
import math
from pathlib import Path
import sys

import straight

START = '2021-09-01'
END = '2024-07-31'
COHORTS = (1000, 1200)


def _empty():
    # Race count, winning top ranks, sum of their expected win probability.
    return [0, 0, 0.0, 0, 0, 0.0]


def _accumulate(target, source):
    for i, value in enumerate(source):
        target[i] += value


def _summary(values):
    n1, y1, p1, n2, y2, p2 = values
    def part(n, y, p):
        return {'races': n, 'wins': y, 'expected_wins': p,
                'win_rate': y / n if n else None,
                'expected_rate': p / n if n else None,
                'residual_rate': (y-p) / n if n else None}
    return {'straight_1000': part(n1, y1, p1), 'control_1200': part(n2, y2, p2)}



def _standardize(strata, minimum):
    matched = {k: v for k, v in strata.items() if v[0] >= minimum and v[3] >= minimum}
    sums = _empty()
    for value in matched.values():
        _accumulate(sums, value)
    weight_total = sum(v[0] + v[3] for v in matched.values())
    result = {'status': 'ok' if weight_total else 'no_overlapping_strata',
              'minimum_per_cohort': minimum, 'matched_strata': len(matched),
              'pooled_reference_races': weight_total,
              'unmatched_strata': len(strata) - len(matched),
              'matched_strata_with_singleton_cohort': sum(min(v[0], v[3]) == 1 for v in matched.values()),
              'matched_cohorts': _summary(sums)}
    metrics = (('win_rate_difference', 'win_rate'),
               ('expected_rate_difference', 'expected_rate'),
               ('residual_rate_difference', 'residual_rate'))
    for output, metric in metrics:
        result[output] = (sum((v[0] + v[3]) / weight_total *
                              (_summary(v)['straight_1000'][metric] -
                               _summary(v)['control_1200'][metric])
                              for v in matched.values()) if weight_total else None)
    return result


def _leave_one_day_out(strata, daily_strata, minimum):
    # Fix the full-sample eligible strata before omission. Re-evaluate minimum
    # support after omission; report any strata lost rather than divide by zero.
    base = {k: v for k, v in strata.items() if v[0] >= minimum and v[3] >= minimum}
    possible, losses, lost_counts = [], 0, []
    for day_rows in daily_strata.values():
        remaining = {}
        for key, value in base.items():
            removed = day_rows.get(key, _empty())
            remaining[key] = [a-b for a, b in zip(value, removed)]
        result = _standardize(remaining, minimum)
        lost = len(base) - result['matched_strata']
        lost_counts.append(lost)
        if result['status'] != 'ok':
            losses += 1
        else:
            possible.append(result)
    out = {'days_omitted': len(daily_strata), 'valid_omissions': len(possible),
           'no_overlap_omissions': losses, 'baseline_eligible_strata': len(base),
           'omissions_losing_strata': sum(n > 0 for n in lost_counts),
           'max_strata_lost': max(lost_counts, default=0),
           'rule': 'fixed full-sample strata; after omission drop strata below minimum and reweight'}
    for metric in ('win_rate_difference', 'expected_rate_difference', 'residual_rate_difference'):
        values = [row[metric] for row in possible]
        out[metric] = {'min': min(values) if values else None,
                       'max': max(values) if values else None}
    out['pooled_reference_races'] = {
        'min': min((v['pooled_reference_races'] for v in possible), default=None),
        'max': max((v['pooled_reference_races'] for v in possible), default=None)}
    return out

def analyse(events, days):
    """Return descriptive cohorts, matched strata and daily sufficient totals.

    `days` must be the independently supplied complete sorted development-day
    calendar; no claim of calendar completeness can be inferred from events.
    Strata use exact field size, official class and HK season; reference weights
    are pooled observed counts restricted to strata present in both cohorts.
    """
    if not isinstance(days, list) or not days or len(set(days)) != len(days) or days != sorted(days):
        raise ValueError('invalid calendar')
    for value in days:
        if straight._day(value).isoformat() != value:
            raise ValueError('invalid calendar day')
    calendar = [d for d in days if START <= d <= END]
    if not calendar:
        raise ValueError('missing evaluation calendar')
    allowed = set(days)
    daily = {d: _empty() for d in calendar}
    daily_strata = {d: {} for d in calendar}
    totals = _empty()
    seasons = defaultdict(_empty)
    strata = defaultdict(_empty)
    reasons = Counter()
    seen = set()
    for event in events:
        day, probabilities = straight._validate(event)
        text = day.isoformat()
        if text not in allowed:
            raise ValueError('event outside supplied calendar')
        key = (text, event.get('venue'), event['race'])
        if key in seen:
            raise ValueError('duplicate race')
        seen.add(key)
        ranks = [r['rank'] for r in event['runners']]
        finishes = [r['finish'] for r in event['runners']]
        if set(ranks) != set(range(1, len(ranks) + 1)):
            raise ValueError('incomplete_rank_order')
        if set(finishes) != set(range(1, len(finishes) + 1)):
            raise ValueError('incomplete_finish_order')
        if probabilities is not None:
            ranked_p = [p for _, p in sorted(zip(ranks, probabilities))]
            if any(a + 1e-12 < b for a, b in zip(ranked_p, ranked_p[1:])):
                raise ValueError('rank_probability_mismatch')
        if text < START:
            reasons['warmup_races'] += 1
            continue
        if text > END:
            raise ValueError('outside dev')
        if event.get('venue') != '沙田' or event.get('track') != 'Turf' or event.get('distance') not in COHORTS:
            reasons['outside_comparison'] += 1
            continue
        if probabilities is None:
            reasons['missing_all_probabilities'] += 1
            continue
        runners = event['runners']
        winners = [i for i, r in enumerate(runners) if r['finish'] == 1]
        ranks = [i for i, r in enumerate(runners) if r['rank'] == 1]
        if len(winners) != 1 or len(ranks) != 1:
            raise ValueError('invalid_winner_or_top_rank')
        top = ranks[0]
        outcome = [int(top == winners[0]), probabilities[top]]
        pos = 0 if event['distance'] == 1000 else 3
        row = _empty()
        row[pos:pos + 3] = [1, *outcome]
        _accumulate(totals, row)
        _accumulate(seasons[straight._season(day)], row)
        _accumulate(daily[text], row)
        grade = event.get('grade')
        if type(grade) is not int or not 1 <= grade <= 5:
            reasons['unknown_class'] += 1
            continue
        season = straight._season(day)
        label = f'{season}|field={len(runners)}|class={grade}'
        _accumulate(strata[label], row)
        day_entry = daily_strata[text].setdefault(label, _empty())
        _accumulate(day_entry, row)
    adjusted = _standardize(strata, 1)
    sensitivity = {str(n): _standardize(strata, n) for n in (2, 3, 5)}
    leave_one_out = {str(n): _leave_one_day_out(strata, daily_strata, n)
                     for n in (1, 2, 3, 5)}
    return {'research_only': True, 'columns': ['n_1000', 'wins_1000', 'expected_1000',
                                              'n_1200', 'wins_1200', 'expected_1200'],
            'overall': _summary(totals),
            'seasons': {key: _summary(value) for key, value in sorted(seasons.items())},
            'standardized': adjusted, 'support_sensitivity': sensitivity,
            'leave_one_day_out': leave_one_out,
            'strata': {key: _summary(value) for key, value in sorted(strata.items())},
            'daily_totals': daily, 'daily_strata': daily_strata,
            'evidence': dict(sorted(reasons.items())), 'eligible_for_promotion': False,
            'limitations': ['descriptive retrospective replay, not independently witnessed pre-race data',
                            'class missing excluded from standardization',
                            'standardization excludes non-overlap strata',
                            'minimum support 2, 3 and 5 are fixed sensitivity thresholds',
                            'leave-one-day-out recalculates weights and may lose strata',
                            'bootstrap must resample whole days jointly and handle empty strata',
                            'weights are pooled observed matched strata; not a causal estimate',
                            'calendar completeness depends on supplied index']}


def run(root):
    import dataset
    days, pack, events, counts = dataset.load_inputs(root)
    if len(events) != 3156 or len(pack) != 3156:
        raise ValueError('incomplete development events')
    months = dataset.monthly_probabilities(events, pack)
    if months != 33 or len([d for d in days if START <= d <= END]) != 264:
        raise ValueError('incomplete development calendar')
    result = analyse(events, days)
    result['source_counts'] = dict(counts)
    result['input_pins'] = dataset.PINS
    result['calibration_months'] = months
    return result


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('straight_diagnostic.py PINNED_DEV_DIR')
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
