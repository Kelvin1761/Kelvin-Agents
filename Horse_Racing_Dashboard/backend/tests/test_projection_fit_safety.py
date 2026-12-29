"""Synthetic regressions for missing calibration and unverified prices."""
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations, product
import math
import pytest
from types import SimpleNamespace
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as d


def test_borrowed_au_fit_ticket_is_withdrawn_without_scratch_list(monkeypatch):
    """借用校準出咗票，但讀唔到退出名單：發佈前收起，下次照樣再試。"""
    start = datetime(2026, 12, 26, 3, tzinfo=timezone.utc)
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm'))
    monkeypatch.setattr(d, '_start', lambda *args: start)
    monkeypatch.setattr(d, '_field', lambda race: {1: race['horses'][0], 2: race['horses'][1]})
    monkeypatch.setattr(d, '_gap', lambda *args: {})
    monkeypatch.setattr(d, '_au_dist', lambda *args: {'projection': True})
    monkeypatch.setattr(d, '_attach_prices', lambda *args, **kwargs: {'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}})
    meeting = SimpleNamespace(folder_paths={'a': '/synthetic'})
    race = {'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': 'A'},
                                         {'horse_number': 2, 'horse_name': 'B'}]}
    data = {'races_by_analyst': {'a': [race]}}
    meta = {'region': 'au', 'date': '2026-12-26'}

    from services.featured_picks import attach
    published = lambda: attach({'meetings': [{'date': '2026-12-26', 'venue': 'X', 'region': 'au'}],
                                'races': {'2026-12-26|X': data}}, scratched=None, now=start.timestamp() - 60)
    monkeypatch.setattr(d, 'au_fit', lambda *args: {'borrowed_day': '2026-12-24'})
    for _ in range(2):
        d.attach_tickets(meeting, meta, data)
        published()
        assert race['ticket_preview'].get('unavailable') is True
        assert 'pools' not in race['ticket_preview']

    monkeypatch.setattr(d, 'au_fit', lambda *args: {'model_id': 'm'})
    d.attach_tickets(meeting, meta, data)
    published()
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'scratch_unknown'}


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
    for missing in (None, set(), {'1', '2'}, {'1', '3'}):
        assert run([1, 2, 3], missing) is None
    assert run([1, 2, 3, 4], card, horses=[]) is None
    assert [leg['race'] for leg in run([1, 2, 3, 4], card, abandoned=True)['legs']] == [1, 3, 4]
    # 位置 Q 要七匹或以上：小馬場唔入選，但核對過就唔會令成張唔見
    assert [leg['race'] for leg in run([1, 2, 3, 4], card, tiny=(1,))['legs']] == [2, 3, 4]
    assert run([1, 2, 3, 4], card, tiny=(1, 2)) is None
    assert run([1, 2, 3], card, tiny=(1,)) is None


def test_ticket_and_parlay_say_which_model_actually_scored(monkeypatch):
    """混合失敗還原咗原有評分：票據同過關照出，但來源要寫原有模型，唔可以聲稱已合併。"""
    field = {n: {'horse_name': str(n)} for n in range(1, 8)}
    start = datetime(2026, 12, 23, 11, tzinfo=timezone.utc)
    combos = list(permutations(field, 3))
    dist = {'Trifecta': {k: 1/len(combos) for k in combos}, 'QP': {k: 1/7 for k in combinations(field, 2)}}
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda region: 'm'))
    monkeypatch.setattr(d, 'load_params', lambda region: {'status': 'ok', 'model_id': 'm', 'fit_until': '2026-12-20'})
    monkeypatch.setattr(d, '_field', lambda race: field)
    monkeypatch.setattr(d, '_start', lambda *a: start)
    monkeypatch.setattr(d, '_gap', lambda *a: {})
    monkeypatch.setattr(d, '_attach_prices', lambda *a, **k: {})

    def run(applied):
        def scored(race, field, *a):
            return dist, list(field)
        monkeypatch.setattr(d, '_hk_dist', scored)
        races = [{'race_number': n, 'horses': [{}], 'score_version': {'key': 'a' * 64, 'blend_applied': applied[n - 1]}} for n in (1, 2, 3)]
        meta = {'region': 'hkjc', 'date': '2026-12-23'}
        d.attach_tickets(SimpleNamespace(folder_paths={'K': '/x/2026-12-23_HV'}), meta, {'races_by_analyst': {'K': races}},
                         hk_snapshots={'K': (None, {'created_at': '2026-12-23T01:00:00+00:00'})}, card_races={'1', '2', '3'})
        return races, meta['parlay_preview']
    races, parlay = run((False, False, False))
    assert [r['ticket_preview']['score_source'] for r in races] == ['engine'] * 3
    assert parlay['score_source'] == 'engine' and {leg['score_source'] for leg in parlay['legs']} == {'engine'}
    races, parlay = run((True, True, True))
    assert parlay['score_source'] == 'blend' and races[0]['score_version']['blend_applied'] is True
    races, parlay = run((True, False, True))
    assert parlay['score_source'] is None and races[1]['ticket_preview']['score_source'] == 'engine'


def test_hk_probabilities_only_attach_to_the_same_scores(tmp_path, monkeypatch):
    import hashlib
    import json
    import types
    horses = {str(n): {'horse_name': f'H{n}', 'python_auto': {
        'scoring_contract_id': 'm', 'ability_score': 50, 'ability_score_raw': 50, 'rank': n}}
        for n in (1, 2)}
    raw = json.dumps({'horses': horses, 'python_auto_model_blend': {'applied': True}}).encode()
    (tmp_path / 'Race_1_Logic.json').write_bytes(raw)
    manifest = {'immutable_prediction_snapshot': True, 'created_at': '2026-01-01T00:00:00+00:00',
                'files': [{'name': 'Race_1_Logic.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}
    field = {n: {'horse_name': f'H{n}', 'ability_score': 50, 'rank': 3-n} for n in (1, 2)}
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(win_probs=lambda *a: {}, top3_probs=lambda *a: {}))
    monkeypatch.setattr(d, 'calibrated', lambda ids, *a: {n: {'win': .5} for n in ids})
    monkeypatch.setitem(sys.modules, 'ticket_preview', types.SimpleNamespace(distribution=lambda *a: {}))
    monkeypatch.setattr(d, '_rank_order', lambda *a: (_ for _ in ()).throw(ValueError('rank mismatch')))
    from services.race_snapshot import score_key
    def run(race):
        d._hk_dist(race, field, (tmp_path, manifest), '2026-01-01',
                   datetime(2026, 1, 1, 1, tzinfo=timezone.utc), {'model_id': 'm', 'beta_win': 1}, {'model_id': 'm'})
    run({'race_number': 1, 'score_version': {'key': score_key({1: 50, 2: 50}), 'blend_applied': True}})
    assert field[1].pop('model_probability') == {'win': .5}
    # 原始分差 0.0002：頁面分一樣，但唔係同一次評分，機率唔可以掛上去
    with pytest.raises(ValueError):
        run({'race_number': 1, 'score_version': {'key': score_key({1: 50.0002, 2: 50}), 'blend_applied': True}})
    assert 'model_probability' not in field[1]


def test_hk_dist_rejects_missing_card_version_before_attaching(tmp_path, monkeypatch):
    import hashlib, json, types
    raw = json.dumps({"horses": {str(n): {"horse_name": f"H{n}", "python_auto": {"scoring_contract_id": "m", "ability_score": 50, "ability_score_raw": 50}} for n in (1, 2)}}).encode()
    (tmp_path / "Race_1_Logic.json").write_bytes(raw)
    manifest = {"immutable_prediction_snapshot": True, "created_at": "2026-01-01T00:00:00+00:00", "files": [{"name": "Race_1_Logic.json", "sha256": hashlib.sha256(raw).hexdigest()}]}
    field = {n: {"horse_name": f"H{n}", "ability_score": 50} for n in (1, 2)}
    monkeypatch.setattr(d, "_mp", lambda: SimpleNamespace(win_probs=lambda *a: {}, top3_probs=lambda *a: {}))
    monkeypatch.setattr(d, "calibrated", lambda ids, *a: {n: {"win": .5} for n in ids})
    monkeypatch.setitem(sys.modules, "ticket_preview", types.SimpleNamespace(distribution=lambda *a: {}))
    monkeypatch.setattr(d, "_rank_order", lambda *a: [])
    with pytest.raises(ValueError):
        d._hk_dist({"race_number": 1}, field, (tmp_path, manifest), "2026-01-01", datetime(2026, 1, 1, 1, tzinfo=timezone.utc), {"model_id": "m", "beta_win": 1}, {"model_id": "m"})
    assert all("model_probability" not in h for h in field.values())


@pytest.mark.parametrize('bad', [{}, None, {'beta_win': None}])
def test_hk_invalid_meeting_params_block_fallback_then_recover(monkeypatch, bad):
    day = '2026-12-23'
    valid = {'model_id': 'm', 'status': 'ok', 'fit_until': '2026-12-20',
             'beta_win': .5, 'alpha': 1., 'a': 0., 'gamma': 1., 'n_days': 21}
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm', WARMUP_DAYS=20))
    monkeypatch.setattr(d, 'load_params', lambda _: valid)
    monkeypatch.setattr(d, '_field', lambda race: {})
    monkeypatch.setattr(d, '_hk_dist', lambda r, f, s, day, at, params, fit: ({}, []))
    monkeypatch.setattr(d, '_attach_prices', lambda *a, **kw: {'pools': {'Q': {}}})
    race = {'race_number': 1, 'start_time': datetime(2026, 12, 23, 11, tzinfo=timezone.utc).timestamp(), 'horses': [{}]}
    joint = {'model_id': 'm', 'fit_until': '2026-12-20', 'lambda2': .8, 'lambda3': .7}
    doc = {'meeting': day + '_HappyValley', 'params': bad, 'fit': joint}
    def show():
        d.attach_tickets(SimpleNamespace(folder_paths={'K': '/synthetic/' + doc['meeting']}),
                         {'region': 'hkjc', 'date': day}, {'races_by_analyst': {'K': [race]}}, hk_doc=doc,
                         hk_snapshots={'K': (None, {'created_at': '2026-12-23T01:00:00Z'})})
        return race['ticket_preview']
    for _ in range(2):
        assert show() == {'unavailable': True, 'notice': 'fit_unreadable'}
    for changed in ({'model_id': 'other'}, {'fit_until': day}, {'fit_until': 'bad'}):
        doc['params'] = {**valid, **changed}
        assert show() == {'unavailable': True, 'notice': 'fit_unreadable'}
    doc['params'] = valid
    for change in ({'model_id': 'other'}, {'fit_until': day}, {'lambda2': None}, {'lambda3': float('nan')},
                   {'lambda3': True}, {'calibration_fit_until': '2026-12-19'}):
        doc['fit'] = {**joint, **change}
        assert show() == {'unavailable': True, 'notice': 'fit_unreadable'}
    doc['fit'] = joint
    assert show()['pools']
