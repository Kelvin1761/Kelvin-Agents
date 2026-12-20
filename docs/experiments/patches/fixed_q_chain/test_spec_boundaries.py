"""Synthetic contract checks; no provider, output selection or recommendations."""
import sys
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
for path in (ROOT / '.agents/skills/shared_racing/scripts',
             ROOT / 'docs/experiments/patches/fixed_q_audit'):
    sys.path.insert(0, str(path))
from fixed_q_diagnostic import band, quote_math
from ticket_preview import preview
from bonus_split import settle, weights
from devig import UnderroundError

BOOK = {1: 2.8, 2: 3.1, 3: 3.4, 4: 3.7}


@pytest.mark.parametrize('gap,expected', [(0, 'C'), (3.999, 'C'), (4, 'B'), (9.999, 'B'),
                                          (10, 'A'), (14.999, 'A'), (15, 'S')])
def test_gap_bins_are_not_full_grade(gap, expected):
    assert band(gap) == expected


def test_10_and_12_percent_are_measured_not_applied_as_gate():
    base = quote_math(BOOK, 2.0, (1, 2))
    p = base['harville']
    for gap in (.10, .12):
        result = quote_math(BOOK, (1 - gap) / p, (1, 2))
        assert result['relative_gap'] == pytest.approx(gap)
        assert result['cash'] == pytest.approx(-gap)
        assert result['stress5'] == pytest.approx((1 - gap) * .95 - 1)
        assert result['stress8'] == pytest.approx((1 - gap) * .92 - 1)
    # A measured point isn't a 10%/12% selection or Grade decision.
    assert 'grade' not in result and 'pass' not in result


def test_stress_haircuts_win_probability_and_snr_differs_from_cash_ev():
    result = quote_math(BOOK, 6.0, (1, 2))
    p = result['harville']
    assert result['stress5'] == pytest.approx(.95 * p * 6 - 1)
    assert result['stress8'] == pytest.approx(.92 * p * 6 - 1)
    assert result['snr'] == pytest.approx(p * 5)
    assert result['snr'] - result['cash'] == pytest.approx(1 - p)


def test_underround_is_rejected_and_missing_runner_is_caller_responsibility():
    with pytest.raises(UnderroundError):
        quote_math({i: 10.0 for i in range(1, 5)}, 6.0, (1, 2))
    # quote_math only receives a price mapping, not the official roster.
    # A three-runner book can be mathematically valid but incomplete for four.
    assert quote_math({1: 2., 2: 2., 3: 2.}, 6., (1, 2))['harville'] > 0


def test_one_ticket_dutching_has_different_whole_ticket_settlement():
    odds, probs = [4., 6., 10.], [.2, .13, .07]
    alloc = weights(odds, 12., 'equal_net')
    r = settle(odds, probs, [alloc])
    leg, whole = r['leg_deduction'], r['whole_ticket_deduction']
    assert max(leg['win_cash']) == pytest.approx(min(leg['win_cash']))
    assert max(whole['win_cash']) > min(whole['win_cash'])
    assert whole['expected_cash'] < leg['expected_cash']
    assert leg['no_win_cash'] == whole['no_win_cash'] == 0


def test_preview_avoids_unknown_duplicate_order_and_post_start():
    now = datetime(2026, 12, 19, tzinfo=timezone.utc); off = now + timedelta(hours=1)
    dist = {'Q': {(1, 2): .3}, 'QP': {(1, 2): .5}, 'Trifecta': {(1, 2, 3): .1}}
    def q(combo, at=now):
        return {'combo': combo, 'price': 5., 'quotation_id': 'q', 'price_captured_at': at.isoformat()}
    for pool, quotes in [('Q', [q([1, 2]), q([2, 1])]),
                         ('Trifecta', [q([3, 2, 1])]), ('Q', [q([1, 2], off)])]:
        out = preview(dist, quotes={pool: quotes}, start=off, sealed=now, fixed=True)
        assert 'bonus' not in out
        assert all('price' not in row for row in out['pools'][pool]['rows'])


def test_stale_receipt_keeps_price_history_but_drops_bonus_estimate(monkeypatch):
    import test_live_binding as chain
    from services import au_exotic_display as display, ticket_display as tickets
    race_data, _ = chain.produce(monkeypatch)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return chain.NOW
    monkeypatch.setattr(display, 'datetime', Clock)
    field = {i: {'horse_name': n} for i, n in enumerate(chain.NAMES, 1)}
    race = {'race_number': 2, 'horses': [{'horse_number': i, **v} for i, v in field.items()]}
    display.attach_au_exotic(race, Path('2026-12-19 Test Race 2-2'), 2,
                             board={'races': {'2': race_data}})
    dist = {'Q': {(1, 2): .3}, 'QP': {(1, 2): .5}, 'Trifecta': {(1, 2, 3): .1}}
    out = tickets._attach_prices(race, field, dist, chain.OFF, 'au', None,
        meta={'date': '2026-12-19', 'venue': 'Test'}, now=chain.NOW + timedelta(seconds=61))
    assert out['fixed_q_evidence']['status'] == 'stale'
    assert 'bonus' not in out
    assert out['pools']['Q']['rows'][0]['at'] == chain.NOW.isoformat()
