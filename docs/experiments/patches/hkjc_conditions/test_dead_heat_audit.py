import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import dead_heat_audit as m


def row(pos, n, code):
    return f'<tr><td>{pos}</td><td>{n}</td><td><a href="/horse?horseid=HK_2020_{code}">Horse</a> ({code})</td></tr>'


def inputs():
    horses = [{'n': n, 'pos': pos} for n, pos in [(1,1),(2,2),(3,2),(4,4)]]
    race = {'date':'2023-01-01','race':1,'venue':'沙田','awt':False,'horses':horses}
    card = {n:{'烙號':f'A{n:03}', 'HKJC馬匹ID':f'HK_2020_A{n:03}'} for n in range(1,5)}
    rows = [row('1',1,'A001'), row('2 平頭馬',2,'A002'), row('2 平頭馬',3,'A003'), row('4',4,'A004')]
    return race, card, rows


def page(rows):
    return '<div class="raceMeeting_select">x</div><div class="performance"><table>' + ''.join(rows) + '</table></div>'


@pytest.fixture(autouse=True)
def heading(monkeypatch):
    monkeypatch.setattr(m.historic, '_page_identity', lambda *args: True)


def test_dead_heat_and_nonfinisher_are_checked():
    race, card, rows = inputs()
    card[5] = {'烙號':'A005', 'HKJC馬匹ID':'HK_2020_A005'}
    out = m.inspect(page(rows+[row('PU',5,'A005')]), race, card)
    assert out == {'win_tie':False, 'place_boundary_tie':True}


def test_win_dead_heat():
    race, card, rows = inputs()
    race['horses'][1]['pos'] = 1
    race['horses'][2]['pos'] = 3
    rows[0] = row('1 平頭馬',1,'A001'); rows[1] = row('1 平頭馬',2,'A002'); rows[2] = row('3',3,'A003')
    assert m.inspect(page(rows),race,card)['win_tie']


@pytest.mark.parametrize('change,error', [
    ('label', 'inconsistent_dead_heat_labels'), ('gap','runner_or_position_mismatch'),
    ('identity','card_identity_mismatch'), ('number','duplicate_number'),
    ('unknown','unknown_nonfinish_status'), ('missing_number','missing_or_invalid_horse_number'),
])
def test_reject_ambiguity(change,error):
    race,card,rows = inputs()
    if change=='label':rows[1]=row('2',2,'A002')
    if change=='gap':race['horses'][3]['pos']=3
    if change=='identity':rows[1]=row('2 平頭馬',2,'A005')
    if change=='number':rows.append(row('WV',1,'A005'))
    if change=='unknown':
        card[5] = {'烙號':'A005', 'HKJC馬匹ID':'HK_2020_A005'}
        rows.append(row('UNKNOWN',5,'A005'))
    if change=='missing_number':rows.append(row('WV','','A005'))
    with pytest.raises(ValueError,match=error):m.inspect(page(rows),race,card)


def test_heading_mismatch(monkeypatch):
    race,card,rows=inputs();monkeypatch.setattr(m.historic,'_page_identity',lambda *args:False)
    with pytest.raises(ValueError,match='heading_mismatch'):m.inspect(page(rows),race,card)


def test_nonfinisher_counts_as_starter_for_place_boundary():
    card = {n:{'烙號':f'A{n:03}', 'HKJC馬匹ID':f'HK_2020_A{n:03}'} for n in range(1,8)}
    pos = [1,2,3,3,5,6]
    race = {'date':'2023-01-01','race':1,'venue':'沙田','awt':False,
            'horses':[{'n':n,'pos':p} for n,p in enumerate(pos,1)]}
    rows = [row(str(p) + (' 平頭馬' if p == 3 else ''),n,f'A{n:03}') for n,p in enumerate(pos,1)]
    rows.append(row('PU',7,'A007'))
    assert m.inspect(page(rows),race,card)['place_boundary_tie'] is True


def test_matching_but_nonstandard_rank_gap_fails():
    race, card, rows = inputs()
    race['horses'][3]['pos'] = 3
    rows[3] = row('3',4,'A004')
    with pytest.raises(ValueError,match='inconsistent_finish_gaps'):
        m.inspect(page(rows),race,card)
