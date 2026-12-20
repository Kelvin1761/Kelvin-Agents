"""Synthetic replay validation: dates, joins, unknowns and chronological isolation."""
import gzip
import json
import pytest

import dataset as d
from compare_conditions import diagnostics, combine


def test_input_hash_and_card_identity(tmp_path):
    f = tmp_path / 'base.jsonl'
    f.write_text('{}\n')
    with pytest.raises(ValueError, match='unpinned'):
        d.pinned(f)
    part = '日期: 2023-10-02\n場次: 第2場\n馬號: 1\n烙號: A123\n'
    h, card = d.parse_card(part, '2023-10-02', 2)
    assert h['場次'] == '第2場' and card[1]['烙號'] == 'A123'
    with pytest.raises(ValueError, match='wrong card'):
        d.parse_card(part, '2023-10-02', 1)
    with pytest.raises(ValueError, match='duplicate'):
        d.parse_card(part + '馬號: 1\n烙號: A456\n', '2023-10-02', 2)


def run(day, status='2', venue='沙田'):
    return dict(date=day, pos=status, venue_track=venue, rating='55', actual_wt='120',
                trainer='T', jockey='J', draw='7', **{'class': '4'})


def history(tmp_path, rows):
    f = tmp_path / 'fake.jsonl.gz'
    with gzip.open(f, 'wt') as stream:
        print(json.dumps(dict(horse_id='HK_2019_A123', runs=rows)), file=stream)
    return d.earlier_runs(f)[0]


def test_previous_not_replaced_by_withdrawal_or_future(tmp_path):
    rows = [run('20/01/2024'), run('02/01/2024'), run('02/01/2024','WX'),
            run('05/01/2024','WV-A'), run('09/01/2024',venue='東京'), run('05/12/2023')]
    h = history(tmp_path, rows)
    _, prev, prev2 = h['A123', '2024-01-20']
    assert [prev['date'], prev2['date']] == ['2024-01-02', '2023-12-05']
    assert h['A123', '2023-12-05'][1:] == (None, None)
    h = history(tmp_path, rows + [run('10/01/2024','PU')])
    assert h['A123', '2024-01-20'][1:] == (None, None)
    with pytest.raises(ValueError, match='multiple'):
        history(tmp_path, rows + [rows[0]])


def test_day_before_pair_exposure_and_zeros():
    def event(day):
        r = dict(rank=1, finish=1, weight=120, rating=58, p=.5, trainer='T', jockey='J',
                 prev={'grade': 3, 'rating':60}, prev2=None)
        return dict(date=day, runners=[r], grade=4, distance=1000, venue='沙田', track='Turf')
    groups = diagnostics([event('2022-11-01'),event('2022-11-01'),event('2022-11-02')])['overall']
    assert groups['seen_pair_on_drop'][0] == 1 and groups['unseen_pair_on_drop'][0] == 2
    a = {'daily_logloss': {'2022-11-01':[2, 1., 1.5]}}
    b = {'daily': []}
    mat, sums = combine(['2022-11-01','2022-11-02'], a, b)
    assert mat == [[2,1,1.5,0,0,0],[0]*6] and sums['overall'] == mat[0]
    with pytest.raises(ValueError, match='calendar|dates'):
        combine(['2022-11-02'],a,b)


def test_month_cutoff_cannot_move_forward(monkeypatch):
    ev = [dict(date='2022-11-24', race=1, runners=[])]
    monkeypatch.setattr(d.replay, 'monthly_fit', lambda pack, cutoff: ({'fit_until':cutoff}, None))
    with pytest.raises(ValueError, match='calibration'):
        d.monthly_probabilities(ev, {})
