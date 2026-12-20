from pathlib import Path
import sys

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
import leader_agreement as a


def test_metrics_agreement_ties_and_outcomes():
    m = [.4, .3, .2, .1]
    row = a.metrics(m, [.1, .2, .3, .4], 2, 0)
    assert row == {'agreed': False, 'n': 4, 'leader_top2': 1, 'leader_win': 0,
                   'model_leader_prob': .4, 'market_prob_model_leader': .1,
                   'market_favorite_prob': .4, 'model_gap': pytest.approx(.1),
                   'model_rank_market_fav': 4}
    assert a.metrics(m, [.4, .4, .1, .1], 0, 2)['agreed']
    assert a.metrics(m, [.1, .4, .4, .1], 1, 2)['model_rank_market_fav'] == 2


@pytest.mark.parametrize('m,p,x,y', [([.5,.5],[.5,.5],0,1), ([.6,.4],[.5,.5],True,1),
    ([.6,.4],[.5,.5],0.,1), ([.6,.4],[.5,.5],0,0), ([.6,.4],[.5,.5],0,2),
    ([.6,.4],[.5,.4],0,1), ([.6,.4],[.2,.3,.5],0,1)])
def test_rejects_invalid(m,p,x,y):
    with pytest.raises(ValueError): a.metrics(m,p,x,y)


def row(agree, n, mp, pp, top, win):
    return dict(agreed=agree, n=n, model_leader_prob=mp, market_prob_model_leader=pp,
                leader_top2=top, leader_win=win)


def test_bins_and_field_boundaries():
    assert [a._bucket(x) for x in [.049999999999, .05, .1, .15, .2, .999]] == [0, 1, 2, 3, 4, 19]
    assert [a._size(x) for x in [2, 3, 4, 7, 8, 11, 12]] == ['2-3','2-3','4-7','4-7','8-11','8-11','12+']


def test_standardization_overlap_and_uncovered():
    rows = [row(True,4,.15,.2,1,1), row(True,4,.15,.2,0,0), row(False,4,.15,.2,1,0),
            row(True,8,.25,.3,1,1), row(False,8,.25,.3,0,0), row(False,8,.25,.3,0,0),
            row(True,12,.4,.45,1,1), row(False,12,.5,.55,1,1)]
    for by in ('A','B','C'):
        r = a.summarize(rows, by)
        assert (r['overlap_strata'], r['overlap_races'], r['uncovered_agreed'], r['uncovered_differs']) == (2,6,1,1)
        assert all(s['low_sample'] for s in r['strata'])
        assert r['standardized'] == {'weight':2, 'agreed_top2':.75, 'differs_top2':.5,
                                     'agreed_win':.75, 'differs_win':0.}


def test_no_common_support_and_validation():
    out = a.summarize([row(True,4,.2,.2,1,1)], 'A')
    assert out['standardized']['weight'] == 0
    assert all(v is None for k,v in out['standardized'].items() if k != 'weight')
    assert out['uncovered_agreed'] == 1 and out['overlap_races'] == 0
    with pytest.raises(ValueError): a.summarize([], 'D')
    with pytest.raises(ValueError): a.summarize([row(True,4,.2,.2,0,1)], 'A')
