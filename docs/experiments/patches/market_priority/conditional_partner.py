"""Conditional partner diagnostics; all inputs and outputs are in memory."""
from __future__ import annotations

import numpy as np

from model_priority_audit import _vector, distributions


def metrics(model, market, first, second):
    """Measure the actual partner conditional on the model leader reaching top two.

    Ties in partner probability and market leadership follow the original,
    stable model ordering. A tied model leader is not eligible. No probability
    or hit is returned for races in which the leader misses the first two.
    """
    model, market = _vector(model), _vector(market)
    if len(model) != len(market):
        raise ValueError('different field size')
    if (isinstance(first, (bool, np.bool_)) or isinstance(second, (bool, np.bool_))
            or not isinstance(first, (int, np.integer)) or not isinstance(second, (int, np.integer))
            or first == second or min(first, second) < 0 or max(first, second) >= len(model)):
        raise ValueError('bad result')
    if np.sum(model == model.max()) != 1:
        raise ValueError('model leader tied')
    priority = np.argsort(-model, kind='stable')
    leader = int(priority[0])
    market_leader = int(priority[np.argmax(market[priority])])
    outcome = 'first' if first == leader else 'second' if second == leader else 'miss'
    methods = distributions(model, market)
    result = {'leader_hit': outcome != 'miss', 'leader_result': outcome,
              'market_leader_same': market_leader == leader, 'methods': {}}
    for name, source in (('model', 'model'), ('market', 'power'), ('partner', 'partner')):
        if outcome == 'miss':
            result['methods'][name] = dict(conditional_nll=None, hit1=None, hit2=None, hit3=None)
            continue
        ordered = methods[source][1]
        q = ordered + ordered.T
        legs = priority[priority != leader]
        probabilities = q[leader, legs]
        total = probabilities.sum()
        if not np.isfinite(total) or total <= 0 or not np.all(np.isfinite(probabilities)) or np.any(probabilities <= 0):
            raise ValueError('invalid conditional partner probabilities')
        probabilities = probabilities / total
        if not np.isclose(probabilities.sum(), 1., rtol=0, atol=1e-12):
            raise ValueError('conditional probabilities do not sum to one')
        actual = second if outcome == 'first' else first
        location = int(np.flatnonzero(legs == actual)[0])
        ranked = np.argsort(-probabilities, kind='stable')
        rank = int(np.flatnonzero(ranked == location)[0])
        loss = -float(np.log(probabilities[location]))
        if not np.isfinite(loss):
            raise ValueError('invalid conditional loss')
        result['methods'][name] = {'conditional_nll': loss, 'hit1': int(rank < 1),
                                   'hit2': int(rank < 2), 'hit3': int(rank < 3)}
    return result
