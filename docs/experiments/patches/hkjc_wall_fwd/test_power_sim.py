import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location('wall_power', Path(__file__).with_name('power_sim.py'))
power = importlib.util.module_from_spec(spec)
spec.loader.exec_module(power)


def test_rejects_non_dev_dates(tmp_path):
    path = tmp_path / 'features.jsonl'
    path.write_text(json.dumps({'date': '2026-10-19', 'arms': {'f': 0.1, 'j': False}}))
    with pytest.raises(ValueError, match='non-dev'):
        power.dev_features(path)


def test_simulations_run_with_missing_j():
    pool = np.array([None, False, True], dtype=object)
    assert isinstance(power.one(np.random.default_rng(10), pool, 'j', 5), bool)


def test_f_fit_ignores_incomplete_races():
    x = np.tile(np.array([[[0.0], [1.0]]]), (18, 1, 1))
    days = np.repeat(np.arange(2), 9)
    valid = np.ones(18, dtype=bool)
    valid[0] = False
    wins = np.zeros(18, dtype=int)
    first = power.fit(x, wins, days, np.ones((1, 2)), 2, 1.0, valid)
    wins[0] = 1
    second = power.fit(x, wins, days, np.ones((1, 2)), 2, 1.0, valid)
    np.testing.assert_allclose(first, second)
