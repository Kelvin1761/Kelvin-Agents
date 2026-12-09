from pathlib import Path
import sys

import pytest

SHARED = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHARED))
from holm import holm
from hkjc_forward_statistics import paired_logloss


def test_aa_is_zero_and_conservative():
    races = [{'date': '2026-12-01', 'meeting': 'm', 'race': 1,
              'rows': [{'a': 0.6, 'b': 0.6, 'winner': True},
                       {'a': 0.4, 'b': 0.4, 'winner': False}]}]
    result = paired_logloss(races)
    assert result['delta_logloss'] == 0
    assert result['p_dlogloss_ge0_boot'] == 1
    assert result == paired_logloss(races)


def test_missing_winner_rejected():
    with pytest.raises(ValueError):
        paired_logloss([{'date': '2026-12-01', 'meeting': 'm', 'race': 1,
                         'rows': [{'a': .5, 'b': .5}, {'a': .5, 'b': .5}]}])


def test_holm_matches_previous_au_algorithm():
    def previous(pvals, alpha=.05):
        m = len(pvals)
        order = sorted(pvals, key=lambda k: (pvals[k], k))
        out, run = {}, 0.0
        for i, k in enumerate(order):
            run = max(run, min(1.0, (m - i) * pvals[k]))
            out[k] = {'p': pvals[k], 'p_holm': run, 'reject': run <= alpha}
        return out
    for p in ({}, {'a': 0, 'b': .025, 'c': .025, 'd': 1}, {'x': .01, 'z': .05}):
        assert holm(p) == previous(p)
