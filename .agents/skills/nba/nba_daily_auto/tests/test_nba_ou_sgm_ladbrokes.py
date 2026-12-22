import hashlib
import json
from datetime import datetime, timezone

from nba_daily_auto import nba_ou_sgm_ladbrokes as lb
from nba_daily_auto import nba_ou_sgm as ou


def leg(name='Alex Sarr', line=10.5, side='over'):
    return dict(player=name, market='pts', ou_line=line, side=side, price=2., p_fair=.5, p_model=.8)


def book():
    return {'two_way': {'points': {'Alexandre Sarr': {'line': 10.5, 'over': {'price': 1.8, 'market_id': 'm', 'entrant_id': 'e'}}}}}


def test_match_alias_source_and_rejections():
    matched, counts = lb.match_legs([leg(), leg(line=11.5), leg(side='under'), leg('Unknown')], book())
    assert counts == {'matched': 1, 'line_mismatch': 1, 'missing_side_or_price': 1, 'missing_player_or_market': 1}
    assert matched[0]['price'] == 1.8 and matched[0]['sportsbet_price'] == 2
    assert matched[0]['p_fair'] == .5
    assert lb.match_legs([dict(leg(), market='fg3m')], book())[1] == {'sgm_not_offered': 1}
    b = book()
    b['two_way']['points']['Alex Sarr'] = b['two_way']['points']['Alexandre Sarr']
    assert lb.match_legs([leg()], b)[1]['ambiguous_player'] == 1
    assert lb.match_legs([leg(), leg('Alexandre Sarr')], book())[1]['ambiguous_player'] == 2


def test_quotes_one_at_a_time_and_failure_and_timeout():
    group = lb.match_legs([leg()], book())[0]
    calls = []
    def quote(event, combos, *, timeout):
        calls.append((event, combos, timeout))
        return [2.4] if len(calls) == 1 else [None]
    now = lambda: datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    tip = datetime(2026, 12, 24, tzinfo=timezone.utc)
    rows = lb.quote_groups([group, group], 'event', 60, tip, quote=quote, clock=lambda: 0, now=now)
    assert [r['status'] for r in rows] == ['quoted', 'no_quote']
    assert all(len(x[1]) == 1 for x in calls)
    assert lb.quote_groups([group], 'event', 0, tip, quote=quote, clock=lambda: 1, now=now)[0]['status'] == 'quote_timeout'
    assert lb.quote_groups([group], 'event', 60, tip, quote=quote, clock=lambda: 0, now=lambda: tip)[0]['status'] == 'late_quote'


def test_record_integrity_and_write_once(tmp_path, monkeypatch):
    snapshot = tmp_path / 'snapshot'; snapshot.mkdir()
    folder = tmp_path / 'folder'; folder.mkdir()
    root = tmp_path / 'root'
    day = '2026-12-24'
    files = {'Game_A_B_Full_Analysis.md.market_legs.json': {'legs': []}, 'Sportsbet_Odds_A_B.json': {'event_start_time': '2026-12-24T05:00:00+00:00'}}
    entries = []
    for name, value in files.items():
        data = json.dumps(value).encode(); (snapshot / name).write_bytes(data)
        entries.append(dict(name=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
    manifest = dict(created_at='2026-12-23T10:00:00+00:00', snapshot_role='production', target_date=day, game_tags=['A_B'], files=entries)
    (snapshot / 'manifest.json').write_text(json.dumps(manifest))
    b = dict(book(), captured_at='2026-12-23T10:01:00+00:00', target_date=day, tag='A_B', ladbrokes_event_id='event')
    (folder / 'Ladbrokes_Odds_A_B.json').write_text(json.dumps(b))
    monkeypatch.setattr(lb, 'own_line_legs', lambda b, *a: lb.match_legs([leg()], b))
    now = datetime(2026, 12, 23, 10, 2, tzinfo=timezone.utc)
    assert lb.record(day, snapshot, folder, root, now=now) == 'no_selections'
    assert lb.record(day, snapshot, folder, root, now=now) == 'already_recorded'
    rows = [json.loads(x) for x in (root / 'forward' / lb.FILE).read_text().splitlines()]
    assert rows[1]['counts']['matched'] == 1
    (snapshot / 'Sportsbet_Odds_A_B.json').write_text('{}')
    root2 = tmp_path / 'root2'
    assert lb.record(day, snapshot, folder, root2, now=now) == 'no_selections'
    assert 'snapshot_integrity_failed' in (root2 / 'forward' / lb.FILE).read_text()
    assert lb.record('2026-12-23', snapshot, folder, root, now=now) == 'ineligible_snapshot'


def test_capture_window():
    created = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    tip = datetime(2026, 12, 24, tzinfo=timezone.utc)
    b = dict(book(), captured_at='2026-12-23T12:01:00+00:00', target_date='2026-12-24', tag='A_B', ladbrokes_event_id='e')
    try:
        lb._valid_book(b, '2026-12-24', 'A_B', created, tip)
    except ValueError as exc:
        assert str(exc) == 'invalid_capture_time'
    else:
        assert False


def test_settle_verified_results_and_idempotency(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from nba_daily_auto import nba_market_ledger
    backend = Path(lb.__file__).resolve().parents[4] / 'Horse_Racing_Dashboard' / 'backend'
    sys.path.insert(0, str(backend))
    from services import nba_tracking
    folder = tmp_path / 'forward'; folder.mkdir()
    legs = [leg('A'), leg('B'), leg('C')]
    decision = dict(row_type='decision', status='selected', day='2026-12-24', game_tag='A_B', ticket_id='x', legs=legs, price=5)
    path = folder / lb.FILE
    path.write_text(json.dumps(decision) + '\n')
    results = [dict(row_type='settlement', target_date='2026-12-24', game_tag='A_B', player=name, market='pts', outcome='hit', actual=value, results_sha256='abc') for name, value in [('A', 11), ('B', 11), ('C', 9)]]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: results)
    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda r: True)
    assert lb.settle('2026-12-24', tmp_path, tmp_path / 'ledger') == 1
    assert lb.settle('2026-12-24', tmp_path, tmp_path / 'ledger') == 0
    settled = json.loads(path.read_text().splitlines()[-1])
    assert settled['ticket_state'] == 'one_miss' and settled['pnl'] == -1


def test_record_selects_and_cross_quotes(tmp_path, monkeypatch):
    snapshot = tmp_path / 'snapshot'; snapshot.mkdir()
    folder = tmp_path / 'folder'; folder.mkdir()
    forward = tmp_path / 'forward'; forward.mkdir()
    day = '2026-12-24'
    players = ['A', 'B', 'C']
    legs = [leg(name) for name in players]
    entries = []
    for name, content in {'Game_X_Y_Full_Analysis.md.market_legs.json': {}, 'Sportsbet_Odds_X_Y.json': {'event_start_time': '2026-12-24T05:00:00+00:00'}}.items():
        data = json.dumps(content).encode(); (snapshot / name).write_bytes(data)
        entries.append(dict(name=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
    (snapshot / 'manifest.json').write_text(json.dumps(dict(created_at='2026-12-23T10:00:00+00:00', snapshot_role='production', target_date=day, game_tags=['X_Y'], files=entries)))
    b = dict(captured_at='2026-12-23T10:01:00+00:00', target_date=day, tag='X_Y', ladbrokes_event_id='event', two_way={'points': {p: {'line': 10.5, 'over': {'price': 2., 'market_id': 'm' + p, 'entrant_id': 'e' + p}} for p in players}})
    (folder / 'Ladbrokes_Odds_X_Y.json').write_text(json.dumps(b))
    sb = dict(row_type='decision', status='selected', day=day, game_tag='X_Y', snapshot_id='snapshot', ticket_id='sb', legs=legs, price=4.)
    (forward / ou.FILES[ou.BUFFER]).write_text(json.dumps(sb) + '\n')
    monkeypatch.setattr(lb, 'own_line_legs', lambda b, *a: lb.match_legs(legs, b))
    def fake(groups, event, deadline, tip, **kwargs):
        return [dict(legs=g, status='quoted', price=5., quote={'decimal_odds': 5.}) for g in groups]
    monkeypatch.setattr(lb, 'quote_groups', fake)
    now = datetime(2026, 12, 23, 10, 2, tzinfo=timezone.utc)
    assert lb.record(day, snapshot, folder, tmp_path, now=now) == 'recorded'
    rows = [json.loads(s) for s in (forward / lb.FILE).read_text().splitlines()]
    cross = next(r for r in rows if r['row_type'] == 'cross_quote')
    assert cross['higher_book'] == 'ladbrokes' and cross['sportsbet_price'] == 4 and cross['ladbrokes_price'] == 5
    assert next(r for r in rows if r['row_type'] == 'decision')['book'] == 'ladbrokes'


def test_second_line_for_same_player_never_overwrites_first():
    from nba_engine.slips import pricing
    price = {'odds': {'numerator': 9, 'denominator': 10}}
    card = {'markets': {m: {'id': m, 'name': 'Player Points O/U - A', 'handicap': line} for m, line in (('m1', 10.5), ('m2', 11.5))},
            'entrants': {m + s: {'id': m + s, 'market_id': m, 'name': s} for m in ('m1', 'm2') for s in ('Over', 'Under')},
            'prices': {m + s + ':x': price for m in ('m1', 'm2') for s in ('Over', 'Under')}}
    item = pricing.parse_event_card(card)['two_way']['points']['A']
    assert item['line'] == 10.5 and {item['over']['market_id'], item['under']['market_id']} == {'m1'}


def test_corrupt_sportsbet_file_only_loses_comparison(tmp_path):
    path = tmp_path / 'x.jsonl'
    path.write_text('{"row_type":"decision"}\n{broken\n[1]\n{"price":NaN}\n{"price":1e999}\n')
    assert lb._sportsbet_rows(path) == [{'row_type': 'decision'}]
    assert lb._sportsbet_rows(tmp_path / 'none') == []


def test_baseline_reference_starts_with_ladbrokes_arm():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_lb_eval', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    rows = [{'row_type': 'snapshot', 'day': '2026-12-24'},
            {'row_type': 'decision', 'day': '2026-12-24', 'ticket_id': 'a', 'status': 'selected'},
            {'row_type': 'settlement', 'day': '2026-12-24', 'ticket_id': 'a', 'outcome': 'hit', 'pnl': 1.0}]
    baseline = [{'day': '2026-12-23', 'live': [{'pnl': -1.0}]}, {'day': '2026-12-24', 'live': [{'pnl': 1.0}]}]
    ref = mod.status(rows={'OU_SGM_LADBROKES': rows}, baseline=baseline)['OU_SGM_LADBROKES']['baseline_reference']
    assert ref['baseline_bets'] == 1 and ref['baseline_roi'] == 1.0


def test_ladbrokes_import_failure_does_not_block_sportsbet_settlement(monkeypatch, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(lb.__file__).parent))
    import nba_daily_auto
    import nba_daily_schedule as schedule
    calls = []
    monkeypatch.setattr(ou, 'settle', lambda *a: 3)
    monkeypatch.delattr(nba_daily_auto, 'nba_ou_sgm_ladbrokes', raising=False)
    monkeypatch.setitem(sys.modules, 'nba_daily_auto.nba_ou_sgm_ladbrokes', None)
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    schedule._ou_sgm_step('2026-12-24', type('L', (), {'step': lambda self, *a, **k: calls.append(a)})())
    assert calls == [('ou_sgm_over_settle', 'ok'), ('ou_sgm_buffer_settle', 'ok'), ('ou_sgm_ladbrokes_settle', 'failed')]


def test_own_line_not_sportsbet_line(monkeypatch):
    side = {'legs': [
        {'player': 'Alexandre Sarr', 'market': 'pts', 'line': 13, 'team': 'WAS', 'p_final': .62, 'availability': 'ok'},
        {'player': 'Alexandre Sarr', 'market': 'pts', 'line': 11, 'team': 'WAS', 'p_final': .74, 'availability': 'ok'}]}
    monkeypatch.setattr(ou, 'signed_buffer', lambda *a, **k: 3.)
    two = {'over': {'price': 1.9, 'market_id': 'm', 'entrant_id': 'o'}, 'under': {'price': 1.8, 'market_id': 'm', 'entrant_id': 'u'}}
    sportsbet = {'player_props_two_way': {lb.CATEGORIES['pts']: {'Alexandre Sarr': {'10.5': {'over': 1.8, 'under': 1.9}}}}}
    legs, counts = lb.own_line_legs({'two_way': {'points': {'Alex Sarr': {'line': 12.5, **two}}}}, side, sportsbet)
    over = next(x for x in legs if x['side'] == 'over')
    assert (over['player'], over['ou_line'], over['p_model'], over['price'], over['entrant_id'], over['sportsbet_lines']) == ('Alexandre Sarr', 12.5, .62, 1.9, 'o', ['10.5'])
    assert counts['own_line_only'] == len(legs) and not counts['same_line']
    # 得一邊價、三分、撞名都唔用
    one = {'line': 12.5, 'over': two['over']}
    assert not lb.own_line_legs({'two_way': {'points': {'Alex Sarr': one}}}, side, sportsbet)[0]
    assert not lb.own_line_legs({'two_way': {'points': {'Alex Sarr': {'line': 12.5, **two}, 'Alexandre Sarr': {'line': 12.5, **two}}}}, side, sportsbet)[0]
    assert lb.own_line_legs({'two_way': {'threes_made': {'Alex Sarr': {'line': 2.5, **two}}}}, side, sportsbet)[1]['sgm_not_offered'] == 1
    # 跨盤種撞名都拒；Sportsbet 比較線壞咗唔可以累到 Ladbrokes
    cross = {'points': {'Alex Sarr': {'line': 12.5, **two}}, 'rebounds': {'Alexandre Sarr': {'line': 5.5, **two}}}
    assert not lb.own_line_legs({'two_way': cross}, side, sportsbet)[0]
    bad = {'player_props_two_way': {lb.CATEGORIES['pts']: {'Alexandre Sarr': {'x': {}}}}}
    assert lb.own_line_legs({'two_way': {'points': {'Alex Sarr': {'line': 12.5, **two}}}}, side, bad)[1]['own_line_only'] == 2
