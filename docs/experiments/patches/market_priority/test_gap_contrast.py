from pathlib import Path
import sys
import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
import gap_contrast as g


def row(n, market, top2, win):
    return {'n': n, 'market_prob_model_leader': market, 'model_leader_prob': .3,
            'leader_top2': top2, 'leader_win': win}


def test_groups_aggregate_and_daily_reconstruct():
    source = {'2026-01-02': [('A', row(4,.15,0,0)), ('B', row(4,.15,1,0)),
                             ('C', row(12,.25,1,1))],
              '2026-01-01': [('S', row(4,.15,1,1)), ('C', row(4,.15,0,0)),
                             ('A', row(8,.25,1,1))]}
    out = g.summarize_days(source)
    assert out['bands'] == {'S': {'n':1,'top2':1,'win':1}, 'A': {'n':2,'top2':1,'win':1},
                            'B': {'n':1,'top2':1,'win':0}, 'C': {'n':2,'top2':1,'win':1}}
    for key in ('10','4','15'):
        c = out['contrasts'][key]
        assert c['day_order'] == ['2026-01-01','2026-01-02']
        assert sum(sum(x[1] + x[4] for x in day) for day in c['days']) == 6
        assert all(0 <= x[0] < len(c['strata']) for day in c['days'] for x in day)
    c = out['contrasts']['10']['summary']
    assert c['overlap_strata'] == 1 and c['overlap_races'] == 4
    assert c['uncovered_hi'] == c['uncovered_lo'] == 1
    assert c['standardized'] == {'weight':2, 'hi_top2':.5, 'lo_top2':.5, 'hi_win':.5, 'lo_win':0.}


def test_no_support_and_exact_boundaries():
    result = g.summarize_days({'2026-01-01': [('S',row(7,.15,1,1)), ('C',row(8,.15,0,0)),
                                               ('B',row(7,.149999,1,0))]})
    c = result['contrasts']['10']
    assert set(c['strata']) == {(3,'4-7'), (3,'8-11'), (2,'4-7')}
    assert c['summary']['overlap_strata'] == 0
    assert all(v is None for k,v in c['summary']['standardized'].items() if k != 'weight')
    assert c['summary']['uncovered_hi'] + c['summary']['uncovered_lo'] == 3


@pytest.mark.parametrize('data', [{}, {'bad': [('S', row(4,.2,1,1))]},
    {'2026-01-01': []}, {'2026-01-01': [('X',row(4,.2,1,1))]},
    {'2026-01-01': [('S',row(4,.2,0,1))]}, {'2026-01-01': [('S',row(4,float('nan'),1,1))]}])
def test_invalid(data):
    with pytest.raises(ValueError): g.summarize_days(data)
