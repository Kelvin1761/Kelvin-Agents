"""The shared feature builder must not inspect present or future results."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hkjc_tabicl_features import feature_values


def test_current_and_future_results_do_not_change_features():
    horse = {'raw': 60, 'debut': False, 'm': {'form_line': 42},
             'f': {'form_score': 40}, 'pos': 1}
    card = {'rating': 42, 'wt': 125, 'draw': 5, 'cls': 4}
    old = {'d': '2026-11-01', 's': 'turf', 'dist': 1200, 'pos': 2,
           'lbw': 1., 'odds': 5., 'rating': 40, 'wt': 124, 'draw': 4, 'cls': 4}
    current = {**old, 'd': '2026-12-23', 'pos': 1}
    future = {**old, 'd': '2027-01-01', 'pos': 2}
    def build():
        return feature_values(horse, card, [old, current, future], '2026-12-23',
                              'turf', 1200, '跑馬地', 12)
    before = build()
    horse['pos'] = 14
    current.update(pos=14, odds=999)
    future.update(pos=14, odds=999)
    after = build()
    assert before.keys() == after.keys()
    for key in before:
        left, right = before[key], after[key]
        assert left == right or (left != left and right != right), key
