"""Synthetic regressions for missing calibration and unverified prices."""
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations, product
import math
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
    expected = [t for leg in (2, 6, 1, order[5]) for t in permutations((9, 3, leg))]
    assert len(expected) == 24
    assert [tuple(x['numbers']) for x in pool['rows']] == expected
    assert pool['method'] == 'roving_two' and pool['bankers'] == [9,3] and pool['legs'] == [2,6,1,order[5]]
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


def _qp_leg(race, first, second, either):
    return {'race': race, 'banker': 1, 'legs': [2, 3], 'qp': [first, second], 'any': either}


def test_qp_parlay_uses_the_three_likeliest_banker_races(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / '.agents/skills/shared_racing/scripts'))
    import ticket_preview as t
    races = [_qp_leg(1, .15, .15, .25), _qp_leg(2, .2, .2, .35), _qp_leg(3, .3, .2, .4), _qp_leg(4, .2, .2, .3)]
    ticket = t.qp_parlay(races)
    assert [leg['race'] for leg in ticket['legs']] == [2, 3, 4]
    assert ticket['lines'] == 20 and ticket['method'] == 'qp_banker_2_3'
    assert math.isclose(ticket['p_three'], .35*.4*.3)
    expected = sum(math.prod(q if hit else 1-q for q, hit in zip((.35, .4, .3), hits))
                   for hits in product((0, 1), repeat=3) if sum(hits) >= 2)
    assert math.isclose(ticket['p_return'], expected)
    assert math.isclose(ticket['p_one'], 1 - .65*.6*.7)
    assert t.qp_parlay(races[:2]) is None and t.qp_parlay(races + [races[0]]) is None
    # 最少中一組唔可以細過任何一組，亦唔可以大過兩組相加
    for bad in (_qp_leg(1, .3, .2, .25), _qp_leg(1, .2, .2, .5), _qp_leg(1, 0, .2, .2)):
        assert t.qp_parlay([bad] + races[1:]) is None


def test_parlay_leg_picks_the_best_banker_and_counts_shared_finishes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / '.agents/skills/shared_racing/scripts'))
    from ticket_preview import distribution
    field = {n: {'horse_name': str(n)} for n in range(1, 8)}
    win = [.05, .3, .1, .25, .05, .15, .1]
    dist = distribution(list(field), win, [min(.95, 3 * w ** .9 / sum(x ** .9 for x in win)) for w in win],
                        {'fit_until': '2026-12-01', 'lambda2': .8, 'lambda3': .7}, '2026-12-23')
    start = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    leg = d._parlay_leg({'race_number': 2}, field, dist, [2, 4, 6, 3, 7, 1, 5], start)
    pair = lambda a, b: dist['QP'][tuple(sorted((a, b)))]
    brute = max(pair(k, a) + pair(k, b) for k in field for a in field for b in field if len({k, a, b}) == 3)
    assert math.isclose(sum(leg['qp']), brute) and leg['banker'] == 2 and leg['legs'] == [4, 6]
    # 膽同兩隻腳包辦頭三嗰陣兩組一齊中，只可以計一次
    both = sum(p for k, p in dist['Trifecta'].items() if set(k) == {2, 4, 6})
    assert both > 0 and math.isclose(leg['any'], sum(leg['qp']) - both)
    assert leg['field'][0] == [2, '2'] and len(leg['field']) == 7


def test_parlay_needs_the_complete_card(monkeypatch):
    """A race missing from the board must hide the parlay, not swap its pick."""
    field = {n: {'horse_name': str(n)} for n in range(1, 8)}
    start = datetime(2026, 12, 23, 11, tzinfo=timezone.utc)
    combos = list(permutations(field, 3))
    dist = {'Trifecta': {k: 1/len(combos) for k in combos},
            'QP': {k: 1/7 for k in combinations(field, 2)}}
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda region: 'm'))
    monkeypatch.setattr(d, 'load_params', lambda region: {'status': 'ok', 'model_id': 'm', 'fit_until': '2026-12-20'})
    small = {n: field[n] for n in range(1, 7)}
    monkeypatch.setattr(d, '_field', lambda race: small if race.get('small') else field)
    monkeypatch.setattr(d, '_start', lambda *a: start)
    monkeypatch.setattr(d, '_gap', lambda *a: {})
    monkeypatch.setattr(d, '_hk_dist', lambda race, field, *a: (dist, list(field)))
    monkeypatch.setattr(d, '_attach_prices', lambda *a, **k: {})
    def run(numbers, card, tiny=(), **extra):
        races = [{'race_number': n, 'horses': [{}], **(extra if n == 2 else {}), **({'small': True} if n in tiny else {})} for n in numbers]
        meta = {'region': 'hkjc', 'date': '2026-12-23', 'parlay_preview': 'stale'}
        d.attach_tickets(SimpleNamespace(folder_paths={'K': '/x/2026-12-23_HV'}), meta, {'races_by_analyst': {'K': races}},
                         hk_snapshots={'K': (None, {'created_at': '2026-12-23T01:00:00+00:00'})}, card_races=card)
        return meta.get('parlay_preview')
    card = {'1', '2', '3', '4'}
    assert run([1, 2, 3, 4], card)['analyst'] == 'K'
    assert run([1, 2, 3], card) is None and run([1, 3, 4], None) is None
    assert run([1, 2, 3, 4], card, horses=[]) is None
    assert [leg['race'] for leg in run([1, 2, 3, 4], card, abandoned=True)['legs']] == [1, 3, 4]
    # 位置 Q 要七匹或以上：小馬場唔入選，但核對過就唔會令成張唔見
    assert [leg['race'] for leg in run([1, 2, 3, 4], card, tiny=(1,))['legs']] == [2, 3, 4]
    assert run([1, 2, 3, 4], card, tiny=(1, 2)) is None
    assert run([1, 2, 3], card, tiny=(1,)) is None
