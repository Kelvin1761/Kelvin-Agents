"""Synthetic invariants for the EXP-142 equal-stake nominal replay."""
from itertools import product
from collections import Counter
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / 'hkjc_conditions'))
import three_leg as t
import dead_heat_place as dh


def test_equal_stake_baskets_and_real_losing_legs():
    a=t.basket([2,3,0])
    assert a == pytest.approx({'singles':5/3, 'doubles':2, 'triple':0, 'seven':11/7})
    assert t.basket([2,3,4]) == pytest.approx({'singles':3,'doubles':26/3,'triple':24,'seven':(2+3+4+6+8+12+24)/7})
    with pytest.raises(ValueError):t.basket([2,None,4])


def test_mixed_equal_weight_is_8_allocations_not_half_all_win_and_all_place():
    w=[2.,3.,5.];p=[1.2,1.4,1.6]
    mixed=t.mixed_orders(w,p)
    expected={k:sum(t.basket([w[i] if bits[i] else p[i] for i in range(3)])[k]
                    for bits in product((0,1),repeat=3))/8 for k in t.STRATEGIES}
    assert mixed['split_every_leg'] == pytest.approx(expected)
    half=(t.basket(w)['triple']+t.basket(p)['triple'])/2
    assert mixed['split_every_leg']['triple'] != pytest.approx(half)
    assert mixed['gap_win_rest_place'] == pytest.approx(t.basket([w[0],p[1],p[2]]))
    assert mixed['gaps_win_rest_place'] == pytest.approx(t.basket([w[0],w[1],p[2]]))
    assert mixed['one_win_equal'] == pytest.approx({k:sum(t.basket([w[i] if j==i else p[j] for j in range(3)])[k] for i in range(3))/3 for k in t.STRATEGIES})


def test_selection_ignores_mutated_results_and_rejects_missing_schedule(monkeypatch):
    monkeypatch.setattr(t.base,'declared_gap',lambda x: x['gap'])
    cards=[{'date':'2023-01-01','race':i,'venue':'沙田', 'gap':i,'picks':[i],
            'finish':i, 'horses':[{'pos':i}]} for i in range(1,5)]
    calendar={'2023-01-01':set(range(1,5))}
    selected,_=t.select_days(cards,calendar=calendar)
    for c in cards:c['finish']=99;c['horses'][0]['pos']=-1
    assert t.select_days(cards,calendar=calendar)[0] == selected
    selected,excluded=t.select_days(cards[:3],calendar=calendar)
    assert selected['2023-01-01'] is None and excluded['invalid_card_or_schedule']==1
    with pytest.raises(ValueError):t.select_days(cards,calendar={})


def test_incomplete_market_and_ineligible_selection_no_replacement(monkeypatch):
    day='2023-01-01'; cards=[{'date':day,'race':n} for n in (1,2,3)]
    chosen={day:[(-3,1,1),(-2,2,2),(-1,3,3)]}
    frozen=[{'date':day,'race':n,'picks':[n]} for n in (1,2,3)]
    monkeypatch.setattr(t,'dividend_tables',lambda r,*a,**k: {'WIN':{r['race']:2}, **({'PLA':{r['race']:1.5}} if r['race'] != 2 else {})})
    out=t.evaluate(cards,chosen,frozen,None,None,mixed=True)
    assert out['complete_days']=={'WIN':1,'PLA':0,'MIX':0}
    assert out['counts']['incomplete_PLA']==1
    assert not any(k in out['summary']['all'] for k in ('one_win_equal','split_every_leg'))
    out=t.evaluate(cards,chosen,frozen[:-1],None,None)
    assert out['counts']['selected_not_eligible']==1 and out['complete_days']['WIN']==0


def test_tied_horse_must_be_selected_unchanged_and_markets_independent():
    day='2023-01-01';cards=[{'date':day,'race':n} for n in (1,2,3)]
    chosen={day:[(-3,1,1),(-2,2,2),(-1,3,3)]}
    ties={(day,n):(n,{'WIN':{n:2},'PLA':{n:1.5}}) for n in (1,2,3)}
    out=t.evaluate(cards,chosen,[],None,None,verified_ties=ties,mixed=True)
    assert out['complete_days']=={'WIN':1,'PLA':1,'MIX':1}
    assert out['counts']['verified_dead_heat_races']==3
    ties[day,2]=(9,{'WIN':{9:2},'PLA':{9:1.5}})
    out=t.evaluate(cards,chosen,[],None,None,verified_ties=ties)
    assert out['counts']['selected_not_eligible']==1


def test_withdrawal_receipt_requires_full_matching_guard():
    race={'date':'x','race':1,'venue':'沙田','positions':{n:n for n in range(1,7)}}
    import hashlib
    html='synthetic'
    found={1:1.5,2:1.4,3:1.3}
    receipt={'page_digest':hashlib.sha256(html.encode()).hexdigest(),'starters':6,
             'paid':found,'withdrawn':[7],'declared':7}
    roster={n:'H'+str(n) for n in range(1,7)}
    assert t._verified_place_count(race,6,html,roster,found,{('x',1,'沙田'):receipt})==3
    with pytest.raises(ValueError,match='receipt mismatch'):
        t._verified_place_count(race,6,html+'x',roster,found,{('x',1,'沙田'):receipt})
    receipt['withdrawn']=[1]
    with pytest.raises(ValueError,match='receipt mismatch'):
        t._verified_place_count(race,6,html,roster,found,{('x',1,'沙田'):receipt})


def test_dead_heat_price_is_not_halved(monkeypatch):
    details={'positions':{1:1,2:1,3:3},'starters':4,'withdrawn':0,'uncertain_starters':False}
    monkeypatch.setattr(dh.audit,'inspect',lambda *a,**kw:details)
    monkeypatch.setattr(dh.audit.historic,'parse_html',lambda _:{'WIN':[{'combination':'1','dividend_hkd_per_10':25.},{'combination':'2','dividend_hkd_per_10':35.}], 'PLA':[{'combination':'1','dividend_hkd_per_10':15.},{'combination':'2','dividend_hkd_per_10':16.}]})
    values,errors=dh.tables('',{}, {})
    assert values['WIN']=={1:2.5,2:3.5} and values['PLA']=={1:1.5,2:1.6} and not errors


def test_same_daily_budget_differs_for_two_half_baskets_and_eight_mixes():
    w=[2.,3.,5.];p=[1.2,1.4,1.6]
    a=t.basket(w); b=t.basket(p)
    mix_half={k:(a[k]+b[k])/2 for k in t.STRATEGIES}
    eight=t.mixed_orders(w,p)['split_every_leg']
    assert mix_half['triple']==pytest.approx((30+2.688)/2)
    assert eight['triple']==pytest.approx(1.6*2.2*3.3)
    assert mix_half['triple']!=pytest.approx(eight['triple'])


def test_reconstructed_rank_inputs_can_change_three_selected_races(monkeypatch):
    # Simulate changing the model inputs after a runner withdrawal. Both cards
    # look structurally complete, but the two selections need not agree.
    monkeypatch.setattr(t.base,'declared_gap',lambda r:r['gap'])
    day='2023-01-01'; initial=[{'date':day,'race':n,'venue':'沙田','picks':[n], 'gap':n} for n in range(1,5)]
    reconstructed=[dict(r) for r in initial]
    reconstructed[0]['gap']=10
    a=t.select_days(initial)[0][day]
    b=t.select_days(reconstructed)[0][day]
    assert {x[1] for x in a}!={x[1] for x in b}
