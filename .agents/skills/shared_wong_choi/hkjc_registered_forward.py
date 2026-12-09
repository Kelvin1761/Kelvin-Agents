"""Building blocks for HKJC registered forward sampling.

Incomplete: this module does not yet collect or seal samples and must not be
connected to a scheduler or used as a forward runner.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))

from model_probability import win_probs


def paired_probabilities(rows, beta_win, delta_logit):
    """Compute paired A/B win probabilities for an already verified full field.

    The caller must validate registration, witness, atom and field completeness.
    """
    if (type(beta_win) not in (int, float) or not math.isfinite(beta_win) or beta_win <= 0
            or type(delta_logit) not in (int, float) or not math.isfinite(delta_logit)
            or delta_logit >= 0 or not isinstance(rows, list) or len(rows) < 2):
        raise ValueError('invalid treatment or field')
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid runner')
        number, raw, group = row.get('horse_no'), row.get('raw'), row.get('group')
        if (type(number) is not int or number < 1 or number in seen
                or type(raw) not in (int, float) or not math.isfinite(raw)
                or type(group) is not bool):
            raise ValueError('invalid or unpaired runner')
        seen.add(number)
    raw = [row['raw'] for row in rows]
    # Reuse the sole win-probability mapping. Adding delta/beta to raw is
    # algebraically identical to adding delta to the group's win logit.
    treated = [row['raw'] + (delta_logit / beta_win if row['group'] else 0)
               for row in rows]
    if any(not math.isfinite(value) for value in treated):
        raise ValueError('nonfinite treated score')
    a, b = win_probs(raw, beta_win), win_probs(treated, beta_win)
    if not all(math.isfinite(float(x)) for x in (*a, *b)):
        raise ValueError('nonfinite probability')
    return [{'horse_no': row['horse_no'], 'group': row['group'],
             'a': float(pa), 'b': float(pb)} for row, pa, pb in zip(rows, a, b)]
