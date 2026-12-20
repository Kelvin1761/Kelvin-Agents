"""Development-only leader-preserving projection; no data access or picks."""
import math
from pathlib import Path
import sys

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from model_priority_audit import MODEL_SHARE, _ordered, _vector, preserve_order


def _inputs(model, market):
    try:
        for raw in (model, market):
            arr = np.asarray(raw)
            if arr.ndim != 1 or arr.dtype.kind not in 'iuf' or arr.dtype.kind == 'b':
                raise ValueError('invalid probabilities')
        m, p = _vector(model), _vector(market)
        if len(m) != len(p) or np.count_nonzero(m == m.max()) != 1:
            raise ValueError('different fields or tied model leader')
        return m, p
    except (TypeError, OverflowError) as exc:
        raise ValueError('invalid probabilities') from exc


def project(model, market):
    """L2-project the 60/40 blend onto leader >= every other runner."""
    m, p = _inputs(model, market)
    leader = int(np.argmax(m))
    blend = MODEL_SHARE * m + (1 - MODEL_SHARE) * p
    rivals = sorted((i for i in range(len(m)) if i != leader), key=lambda i: -blend[i])
    total, count = float(blend[leader]), 1
    included = [leader]
    for i in rivals:
        if blend[i] <= total / count:
            break
        total += float(blend[i])
        count += 1
        included.append(i)
    out = blend.copy()
    out[included] = total / count
    return _vector(out)


def metrics(model, market, first, second):
    """Three losses per method: winner NLL, Q NLL and fixed-leader top-two Brier."""
    m, p = _inputs(model, market)
    if (isinstance(first, (bool, np.bool_)) or isinstance(second, (bool, np.bool_))
            or not isinstance(first, (int, np.integer)) or not isinstance(second, (int, np.integer))
            or first == second or min(first, second) < 0 or max(first, second) >= len(m)):
        raise ValueError('invalid finish')
    first, second = int(first), int(second)
    leader = int(np.argmax(m))
    blend = MODEL_SHARE * m + (1 - MODEL_SHARE) * p
    projected = project(m, p)
    result = {}
    for name, win in (('leader', projected), ('model', m), ('blend', blend),
                      ('ranked', preserve_order(m, p)), ('power', p)):
        ordered = _ordered(win)
        q = ordered + ordered.T
        hit = int(leader in (first, second))
        winner_p, pair_p, leader_p = float(win[first]), float(q[first, second]), float(q[leader].sum())
        if not all(math.isfinite(x) and 0 < x <= 1 for x in (winner_p, pair_p, leader_p)):
            raise ValueError('invalid objective')
        result[name] = (-math.log(winner_p), -math.log(pair_p), float((leader_p - hit) ** 2))
    result['tied'] = bool(np.count_nonzero(projected == projected[leader]) > 1)
    result['changed'] = bool(np.any(blend > blend[leader]))
    return result
