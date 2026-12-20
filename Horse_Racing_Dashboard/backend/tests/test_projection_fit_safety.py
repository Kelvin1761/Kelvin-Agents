"""Synthetic regressions for missing calibration and unverified prices."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as d


def test_missing_fit_preserves_only_matching_started_shadow(monkeypatch):
    start = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start + timedelta(minutes=1)
    monkeypatch.setattr(d, 'datetime', Clock)
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm'))
    monkeypatch.setattr(d, 'au_fit', lambda *args: None)
    monkeypatch.setattr(d, '_start', lambda *args: start)
    field = [{'horse_number': 1, 'horse_name': 'A'}, {'horse_number': 2, 'horse_name': 'B'}]
    shadow = {'status': 'ok', 'runners': [{'no': 1, 'name': 'A'}, {'no': 2, 'name': 'B'}],
              'race_start': start.isoformat(), 'sealed_at': (start - timedelta(minutes=1)).isoformat()}
    race = {'horses': field, 'au_exotic_shadow': shadow, 'ticket_preview': {'historical': True}}
    meeting = SimpleNamespace(folder_paths={'a': '/synthetic'})
    data = {'races_by_analyst': {'a': [race]}}
    d.attach_tickets(meeting, {'region': 'au', 'date': '2026-12-19'}, data)
    assert race['au_exotic_shadow'] == shadow
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'archived'}
    race['horses'][0]['horse_name'] = 'Replacement'
    d.attach_tickets(meeting, {'region': 'au', 'date': '2026-12-19'}, data)
    assert 'au_exotic_shadow' not in race
    assert race['ticket_preview']['unavailable'] is True


def test_unverified_q_never_contributes_ev():
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(minutes=10)
    shadow = {'status': 'ok', 'runners': [{'no': 1, 'name': 'A'}, {'no': 2, 'name': 'B'}],
              'race_start': start.isoformat(), 'sealed_at': now.isoformat(),
              'Q': [{'combo': [1, 2], 'price': 3, 'price_captured_at': now.isoformat()}]}
    race = {'race_number': 1, 'au_exotic_shadow': shadow}
    field = {1: {'horse_name': 'A'}, 2: {'horse_name': 'B'}}
    dist = {'Q': {(1, 2): .5}, 'QP': {(1, 2): .6}, 'Trifecta': {}}
    output = d._attach_prices(race, field, dist, start, 'au', None, now=now)
    assert 'ev' not in output['pools']['Q']['rows'][0]


def test_any_hit_is_bound_to_the_same_podium_and_never_adds_qp_overlap(monkeypatch):
    from itertools import permutations
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / '.agents/skills/shared_racing/scripts'))
    from ticket_preview import _attach_any_hit

    table = {podium: 1/24 for podium in permutations(range(1, 5), 3)}
    for pairs, expected in [([[1, 2], [1, 3], [2, 3]], 1.), ([[1, 2], [1, 3], [1, 4]], .75)]:
        pools = {'QP': {'rows': [{'numbers': pair, 'p': .5} for pair in pairs]},
                 'Q': {'rows': [{'numbers': pair, 'p': 1/6} for pair in pairs]},
                 'Trifecta': {'rows': [{'numbers': xyz, 'p': 1/24} for xyz in list(table)[:3]]}}
        _attach_any_hit(pools, table)
        for pool, target in [('QP', expected), ('Q', .5), ('Trifecta', .125)]:
            assert abs(pools[pool]['p_any'] - target) < 1e-10
        for bad_table in ({}, {k: 1/25 for k in table}):
            group = {'QP': {'rows': pools['QP']['rows']}}
            _attach_any_hit(group, bad_table)
            assert 'p_any' not in group['QP']
        group = {'QP': {'rows': [dict(row, p=.51) for row in pools['QP']['rows']]}}
        _attach_any_hit(group, table)
        assert 'p_any' not in group['QP']


def test_hk_reverse_six_are_mutually_exclusive_and_never_import_trio_prices(monkeypatch):
    from itertools import permutations
    import math
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / '.agents/skills/shared_racing/scripts'))
    import ticket_preview as t
    order = [9, 3, 2, 6, 1, 8]
    field = {n: {'rank': str(i)} for i, n in enumerate(order, 1)}
    sealed = {str(n): {'python_auto': {'rank': i}} for i, n in enumerate(order, 1)}
    ranks = d._rank_order(field, sealed)
    assert ranks == order
    start = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
    combos = list(permutations(sorted(field), 3))
    dist = {'Q': {}, 'QP': {}, 'Trifecta': {k: (j+1)/7260 for j,k in enumerate(combos)}}
    def view(ranking, fixed=False):
        return t.preview(dist, quotes={'Trifecta': [{'combination': [9, 3, 2], 'odds': 99}]},
                         start=start, sealed=start-timedelta(minutes=2), fixed=fixed, hk_ranked=ranking)['pools']
    pool = view(order)['Trifecta']
    expected = [(9,3,2), (3,9,2), (9,3,6), (3,9,6), (9,3,1), (3,9,1)]
    assert [tuple(x['numbers']) for x in pool['rows']] == expected
    assert pool['method'] == 'swap_two' and pool['bankers'] == [9,3] and pool['thirds'] == [2,6,1]
    assert math.isclose(pool['p_any'], sum(dist['Trifecta'][t] for t in expected))
    assert all('price' not in x and 'ev' not in x for x in pool['rows'])
    for bad in [[], order[:5], [True,3,2,6,1,8], [3,3,2,6,1,8], [9,3,2,6,1,4]]:
        assert 'Trifecta' not in view(bad)
    assert len(view(order, fixed=True)['Trifecta']['rows']) == 3
    assert len(view(None)['Trifecta']['rows']) == 3
    dist['Trifecta'].pop((1,2,3))
    assert 'Trifecta' not in view(order)


def test_hk_crossed_ranks_and_noncanonical_numbers_are_rejected(monkeypatch):
    import pytest
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / '.agents/skills/shared_racing/scripts'))
    field = {n: {'rank': n} for n in range(1,6)}
    sealed = {str(n): {'python_auto': {'rank': n}} for n in range(1,6)}
    for bad in (True, 1.0, '01', 4, 7, None):
        with pytest.raises(ValueError):
            d._rank_order({**field, 1: {'rank': bad}}, sealed)
    swapped = {**field, 1: {'rank': 2}, 2: {'rank': 1}}
    with pytest.raises(ValueError):
        d._rank_order(swapped, sealed)
