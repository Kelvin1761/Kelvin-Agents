import gzip
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import three_leg as m


def test_select_all_races_before_outcomes_and_mixed_surface(monkeypatch):
    monkeypatch.setattr(m.base, 'declared_gap', lambda row: row['gap'])
    cards = [{'date': '2022-10-01', 'race': n, 'venue': '沙田AWT' if n == 2 else '沙田',
              'picks': [n], 'gap': gap} for n, gap in [(1, 1), (2, 2), (3, 2), (4, 3)]]
    chosen, excluded = m.select_days(cards)
    assert [x[1] for x in chosen['2022-10-01']] == [4, 2, 3]
    assert not excluded
    chosen, excluded = m.select_days(cards[:-2] + cards[-1:])
    assert chosen['2022-10-01'] is None and excluded['invalid_card_or_schedule'] == 1


def test_equal_stake_allup_and_mix():
    assert m.basket([2, 3, 0]) == pytest.approx({'singles': 5/3, 'doubles': 2, 'triple': 0, 'seven': 11/7})
    assert m.basket([2, 3, 4]) == pytest.approx({'singles': 3, 'doubles': 26/3, 'triple': 24, 'seven': 59/7})


def test_official_place_dividends_for_six_and_seven_runners(tmp_path, monkeypatch):
    path = tmp_path / '2022-10-01_1.html.gz'
    with gzip.open(path, 'wt') as f:
        f.write('synthetic')
    pools = {'PLA': [{'combination': str(n), 'dividend_hkd_per_10': 20} for n in (1, 2)]}
    monkeypatch.setattr(m.base.historic, 'html_result', lambda html, race: pools)
    monkeypatch.setattr(m.base.historic, 'payouts', lambda pool, market, finish: {(1,): 30})
    race = {'date': '2022-10-01', 'race': 1, 'positions': {i: i for i in range(1, 7)}, 'finish': [1, 2, 3]}
    assert set(m.dividend_tables(race, tmp_path, tmp_path)) == {'WIN', 'PLA'}
    race['positions'][7] = 7
    assert set(m.dividend_tables(race, tmp_path, tmp_path)) == {'WIN'}
    pools['PLA'].append({'combination': '3', 'dividend_hkd_per_10': 21})
    assert set(m.dividend_tables(race, tmp_path, tmp_path)) == {'WIN', 'PLA'}
    pools['PLA'].append({'combination': '3', 'dividend_hkd_per_10': 21})
    assert set(m.dividend_tables(race, tmp_path, tmp_path)) == {'WIN'}


def test_no_replacements_and_three_paired_markets(monkeypatch):
    day = '2022-10-01'
    cards = [{'date': day, 'race': n} for n in range(1, 4)]
    chosen = {day: [(-3, 1, 1), (-2, 2, 2), (-1, 3, 3)]}
    frozen = [{'date': day, 'race': n, 'picks': [n]} for n in range(1, 4)]
    monkeypatch.setattr(m, 'dividend_tables', lambda r, *_: {'WIN': {r['race']: 2}, 'PLA': {r['race']: 1.5}})
    out = m.evaluate(cards, chosen, frozen, None, None)
    assert out['complete_days'] == {'WIN': 1, 'PLA': 1, 'MIX': 1}
    assert len(out['matrix'][0]) == 18
    assert out['matrix'][0][:6] == pytest.approx([1, 8, 2, 1, 8, 4])
    assert out['matrix'][0][12:15] == pytest.approx([1, (8+3.375)/2, 1.75])
    assert out['summary']['all']['WIN']['triple']['roi_excluding_biggest_day'] is None
    monkeypatch.setattr(m, 'dividend_tables', lambda r, *_: {} if r['race'] == 2 else {'WIN': {r['race']: 2}})
    out = m.evaluate(cards, chosen, frozen, None, None)
    assert out['matrix'] == [[0] * 18]
    assert out['counts']['incomplete_WIN'] == out['counts']['incomplete_PLA'] == 1

def test_missing_last_race_detected_by_second_fixture_inventory(monkeypatch):
    day = '2023-09-01'
    cards = [dict(date=day,race=i,venue='沙田',picks=[i]) for i in range(1,5)]
    monkeypatch.setattr(m.base, 'declared_gap', lambda x: x['race'])
    calendar = {day: {1,2,3,4}}
    assert m.select_days(cards,calendar=calendar)[0][day][0][1] == 4
    assert m.select_days(cards[:3],calendar=calendar)[0][day] is None
    with pytest.raises(ValueError):
        m.select_days([],calendar=calendar)

def test_split_each_leg_is_average_over_eight_ordered_market_allocations():
    from itertools import product
    win, place = [0., 8., 5.], [1.7, 1.4, 2.]
    r = m.mixed_orders(win, place)
    assert r['gap_win_rest_place']['triple'] == 0
    assert r['one_win_equal']['triple'] == pytest.approx((8*1.7*2+5*1.7*1.4)/3)
    baskets = [m.basket(v) for v in product(*zip(win, place))]
    for strategy in m.STRATEGIES:
        assert r['split_every_leg'][strategy] == pytest.approx(sum(b[strategy] for b in baskets)/8)


def test_verified_tie_must_match_original_pick_and_not_overwrite():
    day = '2023-05-01'
    cards = [dict(date=day,race=i,picks=[i]) for i in range(1,4)]
    picked = {day:[(0,i,i) for i in range(1,4)]}
    verified = {(day,i):(i,{'WIN':{i:1.5},'PLA':{i:1.1}}) for i in range(1,4)}
    got = m.evaluate(cards,picked,[],None,None,verified_ties=verified)
    assert got['summary']['all']['WIN']['triple']['return'] == pytest.approx(1.5**3)
    verified[day,1] = (3,{'WIN':{1:1.5}})
    assert m.evaluate(cards,picked,[],None,None,verified_ties=verified)['matrix'] == [[0]*18]
    with pytest.raises(ValueError,match='duplicate race'):
        m.evaluate(cards,picked,[cards[0]],None,None,verified_ties=verified)

@pytest.mark.parametrize('legs', [
    [(0, 1, 1)] * 3, [(0, 1, 1), (0, 2, 2)], [],
    [(0, i, i) for i in range(1, 5)], [(0, 1, 1), (0, 2, 2), (0, 4, 4)],
    [(0, True, 1), (0, 2, 2), (0, 3, 3)], [(0, 1, True), (0, 2, 2), (0, 3, 3)],
    [(0, 1, 1), (0, 2, 2), (3, 3)], [(0, 1, 1), (0, 2, 2), None],
])
def test_evaluation_rejects_repeated_or_malformed_legs_before_reading_dividends(legs, monkeypatch):
    day = '2023-02-12'
    cards = [dict(date=day, race=i, picks=[i]) for i in (1, 2, 3)]
    # A larger result inventory cannot legitimise a selection outside the card.
    results = cards + [dict(date=day, race=4, picks=[4])]
    monkeypatch.setattr(m, 'dividend_tables', lambda *args: pytest.fail('result opened'))
    with pytest.raises(ValueError, match='three distinct scheduled races'):
        m.evaluate(cards, {day: legs}, results, None, None)


def test_duplicate_or_incomplete_card_cannot_authorize_three_distinct_legs():
    day = '2023-02-12'
    chosen = {day: [(0, i, i) for i in (1, 2, 3)]}
    for numbers in ((1, 2, 3, 3), (1, 2, 3, 5), (1, 2, 3, False)):
        cards = [dict(date=day, race=i) for i in numbers]
        with pytest.raises(ValueError, match='three distinct scheduled races'):
            m.evaluate(cards, chosen, [], None, None)
