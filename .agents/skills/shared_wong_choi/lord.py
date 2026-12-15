"""Pure LORD++ accounting; callers must ensure valid conditional null p-values.

The guarantee requires appropriate independence/conditional super-uniformity; a
shared historical dataset and ordinary bootstrap p-values do not establish it.
This module does not read a queue or authorize a research judgment.
"""
from __future__ import annotations

import math

ALPHA = 0.05
INITIAL_WEALTH = ALPHA / 2


def gamma(index):
    """Positive, prespecified sequence with sum_{i>=1} gamma_i = 1."""
    if type(index) is not int or index < 1:
        raise ValueError('gamma index must be a positive integer')
    return 1.0 / (index * (index + 1))


def initial_state():
    return {'method': 'LORD++', 'alpha': ALPHA, 'initial_wealth': INITIAL_WEALTH,
            'tested': 0, 'rejection_times': [], 'spent': 0.0,
            'wealth': INITIAL_WEALTH, 'rejected': 0}


def _validate(state):
    if not isinstance(state, dict) or state.get('method') != 'LORD++' or state.get('alpha') != ALPHA or state.get('initial_wealth') != INITIAL_WEALTH:
        raise ValueError('invalid LORD state')
    count, times = state.get('tested'), state.get('rejection_times')
    if (type(count) is not int or count < 0 or not isinstance(times, list)
            or any(type(t) is not int or t < 1 or t > count for t in times)
            or times != sorted(set(times)) or state.get('rejected') != len(times)):
        raise ValueError('invalid LORD test history')
    for key in ('spent', 'wealth'):
        if type(state.get(key)) not in (int, float) or not math.isfinite(state[key]) or state[key] < -1e-12:
            raise ValueError('invalid LORD accounting')
    # The rejection times determine every past threshold, including those for
    # non-rejections. Recompute spending so a damaged ledger cannot mint alpha.
    spent = 0.0
    previous = []
    index = 0
    for t in range(1, count + 1):
        spent += INITIAL_WEALTH * gamma(t)
        if previous:
            spent += (ALPHA - INITIAL_WEALTH) * gamma(t - previous[0])
            spent += ALPHA * sum(gamma(t - r) for r in previous[1:])
        if index < len(times) and times[index] == t:
            previous.append(t)
            index += 1
    if not math.isclose(state['spent'], spent, rel_tol=1e-10, abs_tol=1e-12):
        raise ValueError('inconsistent LORD spending')
    expected = INITIAL_WEALTH - spent + ((ALPHA - INITIAL_WEALTH) + ALPHA * (len(times) - 1) if times else 0)
    if not math.isclose(state['wealth'], expected, rel_tol=1e-10, abs_tol=1e-12):
        raise ValueError('inconsistent LORD wealth')


def next_alpha(state):
    _validate(state)
    t = state['tested'] + 1
    times = state['rejection_times']
    amount = INITIAL_WEALTH * gamma(t)
    if times:
        amount += (ALPHA - INITIAL_WEALTH) * gamma(t - times[0])
        amount += ALPHA * sum(gamma(t - r) for r in times[1:])
    if amount > state['wealth'] + 1e-12:
        raise ValueError('insufficient LORD wealth')
    return amount


def advance(state, *, p_value=None, power_at_dev):
    """Return (new state, result). A power skip does not advance test time.

    Power must be established independently of the observed test result and
    eligibility rules fixed in advance; otherwise online FDR need not hold.
    """
    _validate(state)
    if type(power_at_dev) not in (int, float) or not math.isfinite(power_at_dev) or not 0 <= power_at_dev <= 1:
        raise ValueError('valid precomputed power is required')
    new = {**state, 'rejection_times': list(state['rejection_times'])}
    if power_at_dev < 0.5:
        return new, {'status': 'underpowered', 'alpha': None}
    if type(p_value) not in (int, float) or not math.isfinite(p_value) or not 0 <= p_value <= 1:
        raise ValueError('valid p-value required')
    threshold = next_alpha(state)
    t = state['tested'] + 1
    rejected = p_value <= threshold
    new['tested'] = t
    new['spent'] += threshold
    new['wealth'] -= threshold
    if rejected:
        new['rejection_times'].append(t)
        new['rejected'] += 1
        new['wealth'] += ALPHA - INITIAL_WEALTH if new['rejected'] == 1 else ALPHA
    return new, {'status': 'dev_supported' if rejected else 'dev_rejected', 'alpha': threshold}
