"""Family correction for NBA registered forward arms.

The outcome reader and final verdict writer are intentionally not connected until
an independently registered settlement deadline is defined.
"""
import math

from holm import holm


def family_statistics(family, evaluations):
    """Correct over the full registered family, counting missing members as p=1."""
    size = len(family['members'])
    if not size or len(evaluations) > size or family.get('alpha') != .05 or family.get('correction') != 'holm':
        raise ValueError('invalid family')
    pvalues = {}
    for arm_id, evaluation in evaluations.items():
        if not isinstance(arm_id, str) or not arm_id or arm_id.startswith('~'):
            raise ValueError('invalid arm id')
        p = (evaluation.get('statistics') or {}).get('p_dlogloss_ge0_boot')
        pvalues[arm_id] = float(p) if type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1 else 1.0
    for index in range(size - len(evaluations)):
        pvalues[f'~missing-{index}'] = 1.0
    corrected = holm(pvalues, .05)
    return {arm_id: corrected[arm_id] for arm_id in evaluations}
