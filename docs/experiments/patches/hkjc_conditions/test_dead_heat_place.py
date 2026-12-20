import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import dead_heat_place as p
from test_dead_heat_audit import inputs, page


@pytest.fixture
def valid(monkeypatch):
    monkeypatch.setattr(p.audit.historic, '_page_identity', lambda *args: True)
    race, card, rows = inputs()
    pools = {'WIN': [{'combination': '1', 'dividend_hkd_per_10': 20.}],
             'PLA': [{'combination': str(n), 'dividend_hkd_per_10': 15.} for n in (1,2,3)]}
    monkeypatch.setattr(p.audit.historic, 'parse_html', lambda _: pools)
    return race,card,page(rows),pools


def test_official_dividends_not_divided_again(valid):
    race,card,html,pools=valid
    values, errors = p.tables(html,race,card)
    assert values == {'WIN': {1: 2.}, 'PLA': {1:1.5, 2:1.5, 3:1.5}}
    assert errors == {}


def test_pools_independently_validated(valid):
    race,card,html,pools=valid
    pools['WIN'].append(dict(pools['WIN'][0]))
    values, errors = p.tables(html,race,card)
    assert 'WIN' not in values and 'PLA' in values and errors['WIN'] == 'duplicate_dividend'
    pools['WIN'] = [{'combination': '2', 'dividend_hkd_per_10': 20}]
    assert p.tables(html,race,card)[1]['WIN'] == 'dividend_result_mismatch'


def test_dead_heat_first_requires_all_winners(monkeypatch):
    race,card,rows=inputs()
    from test_dead_heat_audit import row
    race['horses'][1]['pos']=1;race['horses'][2]['pos']=3
    rows[0]=row('1 平頭馬',1,'A001');rows[1]=row('1 平頭馬',2,'A002');rows[2]=row('3',3,'A003')
    monkeypatch.setattr(p.audit.historic, '_page_identity', lambda *args: True)
    monkeypatch.setattr(p.audit.historic,'parse_html',lambda _:{'WIN':[{'combination':'1','dividend_hkd_per_10':20}]})
    values, errors = p.tables(page(rows),race,card)
    assert 'WIN' not in values and errors['WIN']=='dividend_result_mismatch'


def test_heading_failure_blocks_both(valid, monkeypatch):
    race,card,html,_=valid
    monkeypatch.setattr(p.audit.historic, '_page_identity',lambda *a:False)
    with pytest.raises(ValueError, match='heading_mismatch'):p.tables(html,race,card)


def test_six_starters_with_withdrawal_rejects_place_only(monkeypatch):
    from test_dead_heat_audit import row
    card = {n:{'烙號':f'A{n:03}', 'HKJC馬匹ID':f'HK_2020_A{n:03}'} for n in range(1,8)}
    pos=[1,2,2,4,5,6]
    race={'date':'2023-01-01','race':1,'venue':'沙田','horses':[{'n':i,'pos':v} for i,v in enumerate(pos,1)]}
    rows=[row(str(v)+(' 平頭馬' if v==2 else ''),i,f'A{i:03}') for i,v in enumerate(pos,1)]
    rows.append(row('WV',7,'A007'))
    monkeypatch.setattr(p.audit.historic, '_page_identity', lambda *a: True)
    monkeypatch.setattr(p.audit.historic,'parse_html',lambda _:{'WIN':[{'combination':'1','dividend_hkd_per_10':20}]})
    values, errors=p.tables(page(rows),race,card)
    assert values == {'WIN': {1:2.}} and errors['PLA']=='six_starters_with_withdrawal'


def test_missing_or_duplicate_pla_never_invalidates_win(valid):
    race,card,html,pools=valid
    pools['PLA'].pop()
    values, errors=p.tables(html,race,card)
    assert 'WIN' in values and 'PLA' not in values and errors['PLA']=='dividend_result_mismatch'
    pools['PLA'].append(dict(pools['PLA'][0]))
    values, errors=p.tables(html,race,card)
    assert 'WIN' in values and 'PLA' not in values and errors['PLA']=='duplicate_dividend'


def test_invalid_money_fails_market_independently(valid):
    race,card,html,pools=valid
    pools['PLA'][0]['dividend_hkd_per_10']=float('nan')
    values, errors=p.tables(html,race,card)
    assert 'WIN' in values and errors['PLA']=='invalid_dividend'
