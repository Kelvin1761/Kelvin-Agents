"""Strict research-only evaluation of preregistered racing candidates.

Inputs must provide verified pre-race fields and frozen win probabilities.
Power must be determined independently before observing the paired outcomes.
"""
import math
import statistics
from datetime import date

import colab_job
import lord
import learning_specificity


def _value(race, row, name):
    name = {'stage': 'prep_stage', 'days_since_last_run': 'days_since_last'}.get(name, name)
    if name in row:
        return row[name]
    if name in row.get('features', {}):
        return row['features'][name]
    if name in race:
        return race[name]
    raise ValueError('missing pre-race field: ' + name)


def validate_selection(proposal):
    domain = proposal.get('domain')
    cat = learning_specificity.catalogue(domain)
    allowed = {x['name'] for x in cat['fields'] + cat['conditions'] if x.get('pit_safe') is True}
    allowed |= {'ability', 'raw'}
    names = [proposal.get('field'), *proposal.get('condition', {})]
    if any(name not in allowed for name in names):
        raise ValueError('selection field not in pre-race whitelist')


def candidate_distribution(race, proposal):
    import numpy as np
    validate_selection(proposal)
    rows = race['rows']
    vals = [_value(race, row, proposal['field']) for row in rows]
    valid = [v for v in vals if type(v) in (int, float) and math.isfinite(v)]
    if not valid:
        return None
    median = statistics.median(valid)
    selected = [type(v) in (int, float) and math.isfinite(v) and v > median and
                all(_value(race, row, k) == expected for k, expected in proposal['condition'].items())
                for row, v in zip(rows, vals)]
    if not any(selected):
        return None
    probs = np.array([row['win_probability'] for row in rows], dtype=float)
    if not np.all(np.isfinite(probs)) or np.any(probs <= 0) or not math.isclose(float(probs.sum()), 1, abs_tol=1e-6):
        raise ValueError('invalid frozen win probabilities')
    factor = {'model_under': 1.10, 'model_over': .90}.get(proposal['direction'])
    if factor is None:
        raise ValueError('invalid direction')
    weighted = probs * np.where(selected, factor, 1.)
    return selected, weighted / weighted.sum()


def pairs_for_race(race, proposal):
    result = candidate_distribution(race, proposal)
    if result is None:
        return None
    _, q = result
    winners = [i for i, row in enumerate(race['rows']) if row.get('pos') == 1]
    if len(winners) != 1:
        raise ValueError('race must have exactly one winner')
    winner = winners[0]
    return {'id': f"{race['date']}|{race['meeting']}|{race['race']}",
            'date': race['date'], 'baseline_loss': -math.log(race['rows'][winner]['win_probability']),
            'candidate_loss': -math.log(q[winner])}


def evaluate(records, proposal, *, allowed_dates, power_at_dev, state, seed=20261215, iterations=10000):
    """Reject every date outside explicit dev whitelist before processing any race."""
    allowed = set(allowed_dates)
    if not allowed:
        raise ValueError('empty dev date whitelist')
    for race in records:
        day = race.get('date')
        try:
            valid = date.fromisoformat(day).isoformat() == day
        except (TypeError, ValueError):
            valid = False
        if not valid or day not in allowed:
            raise ValueError('date outside dev whitelist')
    pairs = [pair for race in records if (pair := pairs_for_race(race, proposal)) is not None]
    result = colab_job.paired_bootstrap(pairs, seed=seed, iterations=iterations) if len({p['date'] for p in pairs}) >= 2 else None
    state, decision = lord.advance(state, power_at_dev=power_at_dev,
                                   p_value=result['p_one_sided'] if result else None, proposal=proposal if result else None)
    return pairs, result, state, decision


def required_field_coverage(records, proposal):
    """Count observed inputs; absence is unknown, never a negative condition."""
    aliases = {'stage': 'prep_stage', 'days_since_last_run': 'days_since_last'}
    names = [proposal['field'], *proposal['condition']]
    counts = {name: 0 for name in names}
    total = 0
    for race in records:
        for row in race['rows']:
            total += 1
            for name in names:
                try:
                    value = _value(race, row, aliases.get(name, name))
                except ValueError:
                    continue
                if value is not None:
                    counts[name] += 1
    return {'rows': total, 'present': counts,
            'missing_entirely': [name for name, count in counts.items() if count == 0]}
