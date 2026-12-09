import math

import pytest

from nba_forward_statistics import loss, paired_logloss


def test_identical_predictions_are_zero_and_not_significant():
    rows = [{'date': '2026-01-01', 'a': .6, 'b': .6, 'y': 1},
            {'date': '2026-01-02', 'a': .3, 'b': .3, 'y': 0}]
    result = paired_logloss(rows)
    assert result['delta_logloss'] == 0
    assert result['ci_95'] == [0, 0]
    assert result['p_dlogloss_ge0_boot'] == 1
    assert result['legs'] == 2 and result['days'] == 2


def test_clustered_bootstrap_and_delta_are_deterministic():
    rows = [{'date': '2026-01-01', 'a': .5, 'b': .8, 'y': 1},
            {'date': '2026-01-01', 'a': .5, 'b': .8, 'y': 0},
            {'date': '2026-01-02', 'a': .5, 'b': .7, 'y': 1}]
    result = paired_logloss(rows)
    expected = sum(loss(r['b'], r['y']) - loss(r['a'], r['y']) for r in rows) / 3
    assert math.isclose(result['delta_logloss'], expected)
    assert result == paired_logloss(rows)


@pytest.mark.parametrize('p,y', [(0, 1), (1, 0), (float('nan'), 1), (.5, True)])
def test_invalid_inputs_rejected(p, y):
    with pytest.raises(ValueError):
        loss(p, y)


def test_market_comparison_uses_common_priced_legs():
    from nba_forward_statistics import market_comparison
    rows = [{'a': .6, 'b': .7, 'y': 1, 'market_devig_close': .5},
            {'a': .3, 'b': .4, 'y': 0, 'market_devig_close': None}]
    result = market_comparison(rows)
    assert result['legs'] == 1 and result['coverage'] == .5
    assert result['a_minus_market_logloss'] == pytest.approx(loss(.6, 1) - loss(.5, 1))
    assert result['b_minus_market_logloss'] == pytest.approx(loss(.7, 1) - loss(.5, 1))


def test_family_holm_includes_missing_members():
    from nba_forward_judge import family_statistics
    family = {'members': [1, 2, 3], 'alpha': .05, 'correction': 'holm'}
    evaluations = {'a': {'statistics': {'p_dlogloss_ge0_boot': .02}}, 'b': {}}
    result = family_statistics(family, evaluations)
    assert result['a']['p_holm'] == pytest.approx(.06)
    assert not result['a']['reject'] and result['b']['p'] == 1
