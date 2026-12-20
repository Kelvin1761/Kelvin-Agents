"""Numerical checks against the shared LORD implementation. No research ledger."""
from pathlib import Path
from statistics import NormalDist
import ast
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lord
import selection_bias_simulation as sim


def test_no_reward_schedule_matches_actual_judgments():
    state = lord.initial_state()
    levels = sim.levels(25)
    for i, alpha in enumerate(levels):
        prop = dict(domain='au', field='ability', condition={'distance': 1000 + i},
                    comparator={'op': 'gt', 'value': '同場賽前中位數'}, direction='model_under')
        state, result = lord.advance(state, proposal=prop, p_value=1, power_at_dev=1)
        assert result['status'] == 'dev_rejected'
        assert alpha == pytest.approx(result['alpha'], rel=1e-14, abs=0)


def test_exact_null_risk_thresholds_and_control():
    import numpy as np
    assert sim.independent_risk([.1, .2]) == pytest.approx(.28)
    levels = sim.levels(6)
    cuts = sim.thresholds(levels)
    for threshold, expected in zip(cuts, levels):
        assert NormalDist().cdf(-threshold) == pytest.approx(expected)
    # First five thresholds are equal. The sixth is stricter.
    scores = np.zeros((3, 6))
    scores[0, 5] = (cuts[0] + cuts[5])/2
    scores[2, 0] = 7.
    fixed, selected = sim._compare(scores, scores, np.asarray(cuts))
    assert fixed.tolist() == [False, False, True]
    assert selected.tolist() == [True, False, True]


def test_staged_uses_numeric_schedule_only_and_refuses_overwrite(tmp_path):
    path = tmp_path / 'null_study.py'
    sim.stage(path)
    schedule, = [ast.literal_eval(row.value) for row in ast.parse(path.read_text()).body
                 if isinstance(row, ast.Assign) and row.targets[0].id == 'SCHEDULE']
    assert schedule == sim.levels()
    with pytest.raises(FileExistsError):
        sim.stage(path)
    for n in (0, -1, 1.5, True, 100001):
        with pytest.raises(ValueError):
            sim.levels(n)
