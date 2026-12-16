from datetime import date, timedelta
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_fix1213_forward as fix
import hkjc_forward_tracker as tracker


def sample(n, value=-0.5):
    start = date(2026, 12, 17)
    return {(start + timedelta(days=i)).isoformat(): {'samedist': [value], 'foreign': [value]}
            for i in range(n)}


def test_first_threshold_and_bootstrap():
    result = fix.evaluate(sample(65), 'samedist', '2027-03-01')
    assert (result['count'], result['horses'], result['verdict']) == (40, 40, 'withdraw')
    assert result['ci'] == [-0.5, -0.5]
    assert fix.evaluate(sample(65, 0), 'foreign', '2027-03-01')['verdict'] == 'keep'
    assert fix.evaluate(sample(59), 'foreign', '2027-03-01').get('verdict') is None


def test_deadline_and_empty():
    assert fix.evaluate(sample(3), 'foreign', '2027-07-31')['trigger'] == '2027-07-31'
    assert 'verdict' not in fix.evaluate({}, 'foreign', '2027-07-31')


def test_offline_never_freezes(monkeypatch, tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'fix1213_s')
    monkeypatch.setattr(fix, 'collect', lambda *args: (_ for _ in ()).throw(OSError('offline')))
    state = {}
    tracker._judge_fix1213(test, state, tmp_path, lambda: 'now')
    assert test.key not in state['judged']
    assert 'offline' in state['fix1213_progress'][test.key]['error']


def test_sparse_waits_then_recovers_after_deadline():
    days = {f'2027-07-{day:02d}': {} for day in range(1, 31)}
    days['2027-07-01'] = {'foreign': [-0.5]}
    assert 'verdict' not in fix.evaluate(days, 'foreign', '2027-07-31')
    days['2027-08-01'] = {'foreign': [-0.5]}
    result = fix.evaluate(days, 'foreign', '2027-08-01')
    assert result['verdict'] == 'withdraw'
    assert result['trigger'] == '2027-07-31'
