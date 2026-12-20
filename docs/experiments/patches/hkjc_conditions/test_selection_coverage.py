import copy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import selection_coverage as tool


@pytest.fixture
def cards(monkeypatch):
    monkeypatch.setattr(tool.three_leg.base, 'declared_gap', lambda card: card['gap'])
    return [dict(date=day, race=n, venue='沙田AWT' if n == 2 else '沙田',
                 picks=[n], gap=gap, horses=[{}] * field)
            for day in ('2022-10-01', '2022-10-02', '2023-10-01')
            for n, gap, field in ((1, 1, 7), (2, 2, 10), (3, 4, 12))]


def item(hit, priced=True):
    return {'hit': hit, 'result_verified': hit is not None, 'payout_verified': priced,
            **({'outcome_reason': 'missing'} if hit is None else {}),
            **({'price_reason': 'unmatched'} if not priced else {})}


def ev(cards, statuses):
    return {(card['date'], card['race']): {'horse': card['race'],
            'WIN': item(*statuses.get((card['date'], card['race']), (True, True))),
            'PLA': item(True)} for card in cards}


def test_sharp_bounds_keep_known_unpriced_hits_and_known_defeats(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    first, second, third = sorted(chosen)
    evidence = ev(cards, {(first, 2): (True, False), (second, 1): (False, True),
                          (second, 2): (None, False), (second, 3): (None, False),
                          (third, 1): (None, False)})
    out = tool.evaluate(cards, chosen, evidence)
    overall = out['overall']
    assert overall['opportunities'] == 3 and overall['jointly_priced'] == 0
    win = overall['markets']['WIN']
    assert (win['all_hits_known'], win['all_hits'], win['known_defeat'], win['unresolved']) == (1, 1, 1, 1)
    assert win['all_three_bounds'] == {'lower_count': 1, 'upper_count': 2,
                                       'lower_rate': 1 / 3, 'upper_rate': 2 / 3}
    assert win['unpriced'] == 3 and win['unpriced_reasons'] == {'unmatched': 3}
    assert win['outcome_missing_reasons'] == {'missing': 2}
    assert overall['markets']['PLA']['all_three_bounds']['lower_count'] == 3
    assert out['groups']['venue']['沙田']['opportunities'] == 3
    assert out['groups']['field']['>=12']['opportunities'] == 3
    assert out['groups']['gap']['<2']['opportunities'] == 3
    assert out['groups']['season']['2022']['opportunities'] == 2


def test_priced_verified_and_missing_reasons_do_not_mix(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    evidence = ev(cards, {})
    key = ('2022-10-01', 1)
    del evidence[key]['PLA']
    out = tool.evaluate(cards, chosen, evidence)
    assert out['overall']['jointly_priced'] == 2
    assert out['overall']['markets']['WIN']['priced_complete'] == 3
    assert out['overall']['markets']['PLA']['unpriced_reasons'] == {'missing': 1}
    assert out['overall']['markets']['PLA']['all_three_bounds']['upper_count'] == 3


def test_missing_leg_evidence_is_unknown_not_a_defeat(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    out = tool.evaluate(cards, chosen, {})
    win = out['overall']['markets']['WIN']
    assert win['all_hits'] == win['known_defeat'] == 0
    assert win['all_three_bounds']['upper_count'] == 3


def test_no_reselection_or_outcome_fields_enter_fixed_choice(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    changed = copy.deepcopy(cards)
    for card in changed:
        card['pos'] = {'arbitrary': 'outcome'}
    assert tool.three_leg.select_days(changed)[0] == chosen
    bad = copy.deepcopy(chosen)
    bad['2022-10-01'][0] = (0, 1, 1)
    with pytest.raises(ValueError, match='fixed gap order'):
        tool.evaluate(cards, bad, {})


def test_incomplete_schedule_and_cross_venue_count_as_excluded(cards):
    day = '2022-10-01'
    cards[0]['venue'] = '跑馬地'
    chosen, _ = tool.three_leg.select_days(cards)
    assert chosen[day] is None
    result = tool.evaluate(cards, chosen, {})
    assert result['excluded'] == {'invalid_or_incomplete_card': 1}
    assert result['overall']['opportunities'] == 2


def test_wrong_identity_and_unverified_or_inconsistent_result_fail(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    evidence = ev(cards, {})
    evidence['2022-10-01', 1]['horse'] = 99
    with pytest.raises(ValueError, match='identity'):
        tool.evaluate(cards, chosen, evidence)
    evidence = ev(cards, {})
    evidence['2022-10-01', 1]['WIN']['result_verified'] = False
    with pytest.raises(ValueError, match='unverified outcome'):
        tool.evaluate(cards, chosen, evidence)
    evidence = ev(cards, {})
    evidence['2022-10-01', 1]['WIN']['hit'] = None
    with pytest.raises(ValueError, match='payout'):
        tool.evaluate(cards, chosen, evidence)


def test_existing_verified_result_adapter_keeps_unpriced_known_hit():
    race = {'date': '2022-10-01', 'race': 1, 'positions': {1: 1, 2: 2, 3: 3}}
    key, row = tool.from_verified_race(race, 1, {'PLA': {1: 1.3, 2: 1.5}},
                                       results_verified=True, place_count=2)
    assert key == ('2022-10-01', 1)
    assert row['WIN']['hit'] is True and row['WIN']['payout_verified'] is False
    assert row['PLA']['hit'] is True and row['PLA']['payout_verified'] is True
    _, no_basis = tool.from_verified_race(race, 1, {}, results_verified=True)
    assert no_basis['WIN']['hit'] is True and no_basis['PLA']['hit'] is None
    with pytest.raises(ValueError, match='payout'):
        tool.from_verified_race(race, 1, {'WIN': {2: 2.}}, results_verified=True, place_count=2)
    with pytest.raises(ValueError, match='unverified'):
        tool.from_verified_race(race, 1, {'WIN': {1: 2.}}, results_verified=False)


def test_cannot_drop_day_or_confuse_horse_with_boolean(cards):
    chosen, _ = tool.three_leg.select_days(cards)
    first = min(chosen)
    with pytest.raises(ValueError, match="removed"):
        tool.evaluate(cards, {**chosen, first: None}, {})
    evidence = ev(cards, {})
    evidence[first, 1]["horse"] = True
    with pytest.raises(ValueError, match="identity"):
        tool.evaluate(cards, chosen, evidence)
    calendar = {k: {1, 2, 3} for k in chosen}
    calendar[first].add(4)
    checked = tool.evaluate(cards, {**chosen, first: None}, {}, calendar=calendar)
    assert checked["overall"]["opportunities"] == 2
