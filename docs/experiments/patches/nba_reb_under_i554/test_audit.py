from datetime import date
from itertools import permutations

import numpy as np
import pytest

import audit as a


def ledger_fixture():
    at = '2026-11-11T21:00:00+11:00'
    base = dict(target_date='2026-11-12', game_tag='A_B', player='Test', market='reb',
                side='over', line=3, post_tip=False, tip_unknown=False, late_write=False,
                tip_off='2026-11-12T10:00:00+11:00')
    model = dict(base, row_type='model_obs', snapshot_created_at=at, snapshot_role='production',
                 snapshot_id='a', odds_captured_at=at, price_at_model=2.2)
    quote = dict(base, row_type='price_obs', captured_at=at, ou_line=2.5,
                 price_source='ou_two_way', price=1.9, complement_price=1.8)
    settled = dict(base, row_type='settlement', actual=2, y=0, outcome='miss')
    return model, quote, settled


def locked(rows):
    return a.locked_lines('2026-11-12', rows, a.Counter())


def test_exact_snapshot_price_settlement_and_idempotence():
    m, q, s = ledger_fixture()
    reference = locked([m, q, s])
    assert len(reference) == 1
    assert reference[0][-1] == 2
    for order in permutations([m, q, s]):
        assert locked(list(order) * 2) == reference
    assert locked([m, q, dict(q, price=1.7), s]) == []
    assert locked([m, q, s, dict(s, actual=3, outcome='hit', y=1)]) == []
    assert locked([m, q, s, dict(s, row_type='no_prediction')]) == []


@pytest.mark.parametrize('change', [
    {'captured_at': '2026-11-11T21:00:01+11:00'}, {'captured_at': '2026-11-11T20:59:59+11:00'},
    {'price_source': 'milestone_one_sided'}, {'ou_line': None}, {'ou_line': 3.0},
    {'line': 4}, {'complement_price': 1}, {'post_tip': True}, {'late_write': True},
    {'tip_unknown': True}, {'tip_off': '2026-11-11T21:00:00+11:00'}])
def test_unusable_two_way_quote(change):
    m, q, s = ledger_fixture()
    assert locked([m, dict(q, **change), s]) == []


def test_first_snapshot_is_locked_before_matching_any_leg():
    m, q, s = ledger_fixture()
    later = dict(m, snapshot_created_at='2026-11-11T21:59:59+11:00', snapshot_id='b')
    for extra in (dict(m, row_type='model_missing'), dict(m, player='Another')):
        assert locked([later, q, s, extra]) == []
    assert len(locked([later, q, s])) == 1
    for change in ({'snapshot_created_at':'2026-11-11T22:00:00+11:00'},
                   {'snapshot_role':'final_refresh'}, {'target_date':'2026-11-13'}):
        assert locked([dict(m, **change), q, s]) == []
    assert locked([m, q, s, dict(m, snapshot_id='tie')]) == []


def test_fallback_void_and_contradiction():
    assert a.settle(2, 30, None) == (2, 'box')
    assert a.settle(2, 30, 2) == (2, 'ledger+box')
    for minutes, ledger in [(0, 2), (30, 'void'), (30, 4), (None, 2)]:
        assert a.settle(2, minutes, ledger)[0] is None
    m, q, s = ledger_fixture()
    assert locked([m, q, dict(s, y=1)]) == []


def test_historical_dates_low_side_and_bands():
    assert not a.market_day('2026-11-11') and a.market_day('2026-11-12')
    assert a.market_day('2026-11-30') and not a.market_day('2026-12-01')
    assert not a.history_day('2021-11-30', 2022)
    assert a.history_day('2021-12-31', 2022)
    for d in ('2026-10-28', '2026-10-31', '2026-11-01', '2026-11-02', '2026-11-30'):
        assert not a.history_day(d, 2027)
    assert a.low(3, 3, .4) == (.6, 0)
    assert a.low(2, 3, .4) == (.6, 1)
    assert [a.change_band(x) for x in (-5, -.1, 5)] == ['down', 'stable', 'up']
    assert a.confidence(.60) == 'high' and a.confidence(.55) == 'ref'
    assert a.confidence(.54999) is None


def test_prior_minutes_no_future_or_long_gap():
    past = [(date(2021, 11, d), 10) for d in (1, 4, 7)]
    assert a.prior_change(date(2021, 11, 10), 15, past) == 'up'
    assert a.prior_change(date(2021, 11, 22), 15, past) == 'up'
    assert a.prior_change(date(2021, 11, 23), 15, past) == 'unknown'
    assert a.prior_change(date(2021, 11, 7), 15, past) == 'unknown'


def test_cluster_all_rows_and_holm():
    groups = a.Groups()
    for day, hits in [('a', [1, 0, 0]), ('b', [1])]:
        for h in hits:
            groups.add('REB', day, .60, h)
    v = a.summary(groups.data['REB'])
    assert v['n'] == 4 and v['d'] == 2
    assert v['mean'][0] == .5 and np.isclose(v['mean'][2], .1)
    assert v['lo'][2] < 0 < v['hi'][2]
    assert a.primary_p(v) == 1
    assert a.holm(dict(REB=.01, PTS=.02, AST=.2, FG3M=1))['REB'] == .04


def test_discovery_exclusion_names_dates_lines_and_sides():
    keys = a.discovery_keys([
        dict(day='2026-11-12', tag='GS_OKC', pl='Cameron Johnson', s='REB', side='under'),
        dict(day='2026-11-13', tag='GS_OKC', pl='Other', s='PTS', side='over'),
        dict(day='2026-12-01', tag='GS_OKC', pl='Forbidden', s='PTS', side='over'),
    ])
    assert ('2026-11-12', 'GSW_OKC', 'cameronjohnson', 'REB') in keys
    assert ('2026-11-13', 'GSW_OKC', 'other', 'PTS') in keys
    assert not any(k[0] == '2026-12-01' for k in keys)
    assert a.discovery_key('2026-11-12', 'GSW_OKC', 'Cam Johnson', 'REB') in keys
    assert a.discovery_key('2026-11-12', 'GSW_OKC', 'Cam Johnson', 'AST') not in keys


def test_other_side_can_confirm_but_cannot_override_void_or_conflict():
    m, q, s = ledger_fixture()
    under = dict(s, side='under', outcome='hit', y=1)
    assert locked([m, q, under]) == locked([m, q, s])
    assert locked([m, q, s, under]) == locked([m, q, s])
    assert locked([m, q, s, dict(under, actual=None, outcome='void', y=None)]) == []
    assert locked([m, q, s, dict(under, actual=3, outcome='miss', y=0)]) == []
