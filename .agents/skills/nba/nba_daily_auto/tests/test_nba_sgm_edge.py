from datetime import datetime, timezone
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import nba_sgm_edge as edge


def test_select_distinct_role_and_minutes_risk():
    names = ['A', 'B', 'C', 'D', 'E', 'F']
    legs = [dict(player=n, market='pts', line=10, side='over', p_final=p, price=2)
            for n, p in zip(names, [.9, .8, .75, .7, .69, .48])]
    legs.insert(1, dict(legs[0], market='reb', p_final=.85))
    players = [dict(name=n, gamelog={'MIN': [m]*10, 'l10_dates': ['Dec 01, 2026']*10})
               for n, m in zip(names, [30, 28, 34, 35, 35, 35])]
    players[4]['gamelog']['MIN'] = [5, 40]*5
    package = {'injuries': {}, 'meta': {'availability': {'status': 'verified', 'captured_at': '2026-12-17T09:00:00+00:00'}}, 'players': {'x': players}}
    sidecar = {'event_start_time': '2026-12-18T15:00:00+00:00', 'legs': legs}
    chosen = edge.select(sidecar, package, datetime(2026, 12, 17, 10, tzinfo=timezone.utc))
    assert [x['player'] for x in chosen] == ['A', 'C', 'D']
    package['injuries'] = {'x': {'C': 'Questionable', 'D': 'Out'}}
    assert edge.select(sidecar, package, datetime(2026, 12, 17, 10, tzinfo=timezone.utc)) == []


def test_select_excludes_doubtful_accented_name_and_leg_availability():
    names = ['Nikola Jokic', 'B', 'C', 'D']
    legs = [dict(player=n, market='pts', line=10, side='over', p_final=.9-i*.05, price=2,
                 availability='dtd' if n == 'B' else 'ok') for i, n in enumerate(names)]
    players = [dict(name=n, gamelog={'MIN': [34]*10, 'l10_dates': ['Dec 01, 2026']*10}) for n in names]
    package = {'injuries': {'x': {'Nikola Jokić': 'Questionable'}}, 'players': {'x': players},
               'meta': {'availability': {'status': 'verified', 'captured_at': '2026-12-17T09:00:00+00:00'}}}
    sidecar = {'event_start_time': '2026-12-18T15:00:00+00:00', 'legs': legs}
    assert [leg['player'] for leg in edge.select(sidecar, package, datetime(2026, 12, 17, 10, tzinfo=timezone.utc))] == ['C', 'D']


def _edge_rows(n, unsettled=()):
    key = lambda i: {'day': '2026-12-18' if i < 598 else '2026-12-19', 'game_tag': f'{i:04d}'}
    return ([{'row_type': 'decision', 'status': 'quoted', **key(i)} for i in range(n)]
            + [{'row_type': 'settlement', 'outcome': 'hit', 'pnl': 1, **key(i)} for i in range(n) if i not in unsettled])


def test_cutoff_day_must_be_fully_settled_and_rows_unique(tmp_path):
    import nba_forward_tracker as tracker
    import pytest
    module = tracker._load('docs/experiments/patches/nba_sgm_edge_forward/evaluate.py')
    waiting = _edge_rows(602, unsettled={601})
    state = module.status(rows=waiting)[module.TEST]
    assert state['bets'] == 601 and not state['ready'] and state['missing']['date'] == '2026-12-19'
    assert module.evaluate(out_dir=tmp_path, rows=waiting)[module.TEST]['status'] == 'not_ready' and not list(tmp_path.iterdir())
    void = waiting + [{'row_type': 'settlement', 'outcome': 'void', 'pnl': 0, 'day': '2026-12-19', 'game_tag': '0601'}]
    assert module.evaluate(out_dir=tmp_path, rows=void)[module.TEST]['n_bets'] == 601
    settled = _edge_rows(1)[1:]
    with pytest.raises(ValueError, match='冇對應'):
        module.status(rows=settled * 1)
    with pytest.raises(ValueError, match='重複結算'):
        module.status(rows=_edge_rows(1) + settled)


def test_frozen_verdict_survives_later_shrink_and_ledger_failure(tmp_path, monkeypatch):
    """第 10 項：凍結咗嘅判決同通知重試唔受最新進度控制。"""
    import json
    import nba_forward_tracker as tracker
    published, sent = [], []
    class Board:
        def row(self, key, *args, **kwargs): return {'key': key, **kwargs}
        def publish(self, domain, rows, **kwargs): published[:] = rows
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'SGM_EDGE')
    path = tmp_path / 'forward/sgm_edge_v1.jsonl'
    path.parent.mkdir()
    def run(rows):
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path, tests=(test,), notify=lambda k, m: sent.append((k, m)))[test.key]
    run(_edge_rows(600))
    first = sent[-1]
    assert first[0] == 'forward-ready:sgm_edge'
    # 凍結之後只用凍結檔：帳縮水、變多、壞咗都唔影響顯示；通知照用同一個 key 重試（notify_once 去重）
    for rows in (_edge_rows(599), _edge_rows(700), _edge_rows(600) + _edge_rows(1)):
        item = run(rows)
        assert item['bets'] == 600 and item['verdict'] and sent[-1] == first
        assert published[0]['status'] == 'decided' and published[0]['count'] == 600
        assert '最新' not in (published[0].get('note') or '')


def test_evaluation_waits_for_600(tmp_path):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_edge_forward/evaluate.py'
    spec = importlib.util.spec_from_file_location('sgm_edge_eval', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = _edge_rows(599)
    assert not module.status(rows=rows)[module.TEST]['ready']
    assert module.evaluate(out_dir=tmp_path, rows=rows)[module.TEST]['status'] == 'not_ready'
    assert not list(tmp_path.iterdir())


def test_record_no_quote_and_idempotent(tmp_path):
    import json
    from types import SimpleNamespace
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    now = datetime(2026, 12, 17, 10, tzinfo=timezone.utc)
    def write(name, data):
        (snap / name).write_text(json.dumps(data))
    write('manifest.json', {'target_date': '2026-12-18', 'snapshot_role': 'production',
                           'created_at': now.isoformat(), 'game_tags': ['A_B']})
    legs = [dict(player=n, market='pts', line=10, side='over', p_final=.8, price=2) for n in ('A', 'B')]
    write('Game_A_B_Full_Analysis.md.market_legs.json', {'event_start_time': '2026-12-18T15:00:00+00:00', 'legs': legs})
    write('nba_game_data_A_B.json', {'injuries': {}, 'meta': {'availability': {'status': 'verified', 'captured_at': now.isoformat()}},
                                    'players': {'x': [dict(name=n, gamelog={'MIN': [34]*10, 'l10_dates': ['Dec 01, 2026']*10}) for n in ('A', 'B')]}})
    write('Sportsbet_Odds_A_B.json', {})
    import hashlib
    manifest = json.loads((snap / 'manifest.json').read_text())
    manifest['files'] = [{'name': f.name, 'sha256': hashlib.sha256(f.read_bytes()).hexdigest()}
                         for f in snap.iterdir() if f.name != 'manifest.json']
    write('manifest.json', manifest)
    quote = lambda *args: SimpleNamespace(quote={'status': 'missing'})
    assert edge.record('2026-12-18', snap, tmp_path, now=now, quote=quote) == 'recorded'
    assert edge.record('2026-12-18', snap, tmp_path, now=now, quote=quote) == 'already_recorded'
    rows = [json.loads(x) for x in (tmp_path / 'forward/sgm_edge_v1.jsonl').read_text().splitlines()]
    assert rows[-1]['status'] == 'no_quote'
    assert edge.settle('2026-12-18', tmp_path, tmp_path) == 0


def test_settle_reuses_ledger_and_is_idempotent(tmp_path, monkeypatch):
    import json
    import nba_market_ledger
    folder = tmp_path / 'forward'
    folder.mkdir()
    path = folder / 'sgm_edge_v1.jsonl'
    legs = [dict(player=n, market='pts', line=10, side='over') for n in ('A', 'B')]
    row = {'row_type': 'decision', 'status': 'quoted', 'day': '2026-12-18', 'game_tag': 'A_B',
           'legs': legs, 'quote': {'decimal_odds': 3}}
    path.write_text(json.dumps(row) + '\n')
    ledger = [dict(row_type='settlement', target_date='2026-12-18', game_tag='A_B',
                   player=n, market='pts', line=10, side='over', outcome=result, results_sha256='abc')
              for n, result in [('A', 'hit'), ('B', 'miss')]]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *args: ledger)
    assert edge.settle('2026-12-18', tmp_path, tmp_path) == 1
    assert edge.settle('2026-12-18', tmp_path, tmp_path) == 0
    assert json.loads(path.read_text().splitlines()[-1])['pnl'] == -1


def test_reference_pairs_exact_line_and_optional_files(tmp_path):
    import json
    legs = [dict(player='Alexandre Sarr', market='pts', line=20)]
    assert edge._reference(tmp_path, 'A_B', legs) is None
    (tmp_path / 'Ladbrokes_Odds_A_B.json').write_text(json.dumps({'two_way': {'points': {
        'Alex Sarr': {'line': 19.5, 'over': {'price': 2}, 'under': {'price': 2}}}}}))
    (tmp_path / 'Ladbrokes_SGM_A_B.json').write_text(json.dumps({'odds': 3, 'legs': []}))
    ref = edge._reference(tmp_path, 'A_B', legs)
    assert ref['odds'] == 3
    assert legs[0]['ladbrokes_two_way']['over_devig'] == .5
    assert legs[0]['ladbrokes_two_way']['under_devig'] == .5
    different = [dict(player='Alexandre Sarr', market='pts', line=21)]
    edge._reference(tmp_path, 'A_B', different)
    assert 'ladbrokes_two_way' not in different[0]


def test_scheduler_addon_failure_is_isolated(tmp_path, monkeypatch):
    import nba_daily_schedule as schedule
    class Log:
        def __init__(self): self.events = []
        def step(self, *a, **kw): self.events.append((a, kw))
    log = Log()
    monkeypatch.setattr(edge, 'record', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('oops')))
    schedule._sgm_edge_step('2026-12-18', log, snapshot=tmp_path, folder=tmp_path)
    assert log.events[0][0] == ('sgm_edge_record', 'failed')


def test_snapshot_integrity_blocks_tampering(tmp_path):
    import json
    snap = tmp_path / 'snap'
    snap.mkdir()
    now = datetime(2026, 12, 17, 10, tzinfo=timezone.utc)
    (snap / 'manifest.json').write_text(json.dumps({'target_date': '2026-12-18', 'snapshot_role': 'production',
        'created_at': now.isoformat(), 'game_tags': ['A_B'], 'files': []}))
    (snap / 'Sportsbet_Odds_A_B.json').write_text('{}')
    import pytest
    with pytest.raises(ValueError, match='snapshot_integrity_failed'):
        edge.record('2026-12-18', snap, tmp_path, now=now)
    assert not (tmp_path / 'forward/sgm_edge_v1.jsonl').exists()


def test_registered_tracker_waits_and_publishes(tmp_path, monkeypatch):
    import nba_forward_tracker as tracker
    published, notified = [], []
    class Board:
        def row(self, key, *args, **kwargs): return {'key': key, **kwargs}
        def publish(self, domain, rows, **kwargs): published.extend(rows)
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'SGM_EDGE')
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                           tests=(test,), notify=lambda *args: notified.append(args))
    assert report[test.key]['bets'] == 0
    assert not report[test.key]['ready']
    assert published[0]['minimum'] == 600
    assert not notified
    assert not (tmp_path / 'EXP-20261218-09-SGM_EDGE-result.json').exists()
    report.update({t.key: {'error': 'isolated test'} for t in tracker.FORWARD_TESTS if t != test})
    assert '0/600 注' in tracker.summary_line(report)


def test_record_quote_window_and_tip(tmp_path, monkeypatch):
    import hashlib
    import json
    from datetime import timedelta
    from types import SimpleNamespace
    import nba_sgm_quote
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    created = datetime(2026, 12, 17, 10, tzinfo=timezone.utc)
    legs = [dict(player=n, market='pts', line=10, side='over', p_final=.8, price=2) for n in ('A', 'B')]
    def write(name, value):
        (snap / name).write_text(json.dumps(value))
    write('Game_A_B_Full_Analysis.md.market_legs.json', {'event_start_time': '2026-12-17T10:40:00+00:00', 'legs': legs})
    write('nba_game_data_A_B.json', {'injuries': {}, 'meta': {'availability': {'status': 'verified', 'captured_at': created.isoformat()}},
        'players': {'x': [dict(name=n, gamelog={'MIN': [34]*10, 'l10_dates': ['Dec 01, 2026']*10}) for n in ('A', 'B')]}})
    write('Sportsbet_Odds_A_B.json', {})
    write('manifest.json', {'target_date': '2026-12-18', 'snapshot_role': 'production', 'created_at': created.isoformat(),
        'game_tags': ['A_B'], 'files': [{'name': p.name, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in snap.iterdir()]})
    monkeypatch.setattr(nba_sgm_quote, 'quote_valid', lambda *a, **kw: True)
    for index, (record_min, quote_min, expected) in enumerate([(5, 5, 'quoted'), (5, 61, 'late_quote'),
                                                                 (5, 40, 'late_quote'), (60, 60, 'late_quote'),
                                                                 (40, 40, 'late_quote')]):
        now = created + timedelta(minutes=record_min)
        calls = []
        def quote(*args):
            calls.append(True)
            return SimpleNamespace(quote={'captured_at': (created + timedelta(minutes=quote_min)).isoformat()})
        root = tmp_path / str(index)
        assert edge.record('2026-12-18', snap, root, now=now, quote=quote) == 'recorded'
        rows = [json.loads(x) for x in (root / 'forward/sgm_edge_v1.jsonl').read_text().splitlines()]
        assert rows[-1]['status'] == expected
        if record_min >= 40:
            assert not calls


def test_record_rejects_quote_received_after_window(tmp_path, monkeypatch):
    """Astra r2: request sent 21:59:59 Sydney, price back 22:00:02 -> late_quote."""
    import hashlib
    import json
    from datetime import timedelta
    from types import SimpleNamespace
    import nba_sgm_quote
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    created = datetime(2026, 12, 17, 10, tzinfo=timezone.utc)  # 21:00 Sydney
    legs = [dict(player=n, market='pts', line=10, side='over', p_final=.8, price=2) for n in ('A', 'B')]
    def write(name, value):
        (snap / name).write_text(json.dumps(value))
    write('Game_A_B_Full_Analysis.md.market_legs.json', {'event_start_time': '2026-12-18T00:40:00+00:00', 'legs': legs})
    write('nba_game_data_A_B.json', {'injuries': {}, 'meta': {'availability': {'status': 'verified', 'captured_at': created.isoformat()}},
        'players': {'x': [dict(name=n, gamelog={'MIN': [34]*10, 'l10_dates': ['Dec 01, 2026']*10}) for n in ('A', 'B')]}})
    write('Sportsbet_Odds_A_B.json', {})
    write('manifest.json', {'target_date': '2026-12-18', 'snapshot_role': 'production', 'created_at': created.isoformat(),
        'game_tags': ['A_B'], 'files': [{'name': p.name, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in snap.iterdir()]})
    monkeypatch.setattr(nba_sgm_quote, 'quote_valid', lambda *a, **kw: True)
    ticks = iter([created + timedelta(minutes=59, seconds=59), created + timedelta(hours=1, seconds=2)])
    quote = lambda *a: SimpleNamespace(quote={})
    assert edge.record('2026-12-18', snap, tmp_path / 'r', now=created + timedelta(minutes=59, seconds=59),
                       quote=quote, clock=lambda: next(ticks)) == 'recorded'
    rows = [json.loads(x) for x in (tmp_path / 'r/forward/sgm_edge_v1.jsonl').read_text().splitlines()]
    assert rows[-1]['status'] == 'late_quote'


def test_scheduler_settles_using_real_ledger_path(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    import nba_daily_schedule as schedule
    day = '2026-12-19'
    root = tmp_path / 'market'
    monkeypatch.setenv(schedule.market_ledger.ENV_ROOT, str(root))
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path)
    legs = [dict(player=n, market='pts', line=10, side='over') for n in ('A', 'B')]
    decision = dict(row_type='decision', status='quoted', day=day, game_tag='A_B',
                    legs=legs, quote={'decimal_odds': 3})
    path = tmp_path / 'forward' / 'sgm_edge_v1.jsonl'
    path.parent.mkdir()
    path.write_text(json.dumps(decision) + '\n')
    ledger = schedule.market_ledger.ledger_path(root, day)
    ledger.parent.mkdir(parents=True)
    rows = [dict(leg, row_type='settlement', target_date=day, game_tag='A_B',
                 outcome=outcome, results_sha256='abc') for leg, outcome in zip(legs, ['hit', 'void'])]
    log = Mock()
    ledger.write_text(json.dumps(rows[0]) + '\n')
    schedule._sgm_edge_step(day, log)
    log.step.assert_called_once_with('sgm_edge_settle', 'ok', result=0)
    assert path.read_text() == json.dumps(decision) + '\n'
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    schedule._sgm_edge_step(day, log)
    log.step.assert_called_with('sgm_edge_settle', 'ok', result=1)
    settled = path.read_bytes()
    assert json.loads(settled.splitlines()[1])['outcome'] == 'void'
    schedule._sgm_edge_step(day, log)
    log.step.assert_called_with('sgm_edge_settle', 'ok', result=0)
    assert path.read_bytes() == settled


def test_incomplete_frozen_result_cannot_become_pass(tmp_path):
    import json
    import nba_forward_tracker as tracker
    test = next(t for t in tracker.FORWARD_TESTS if t.test == 'SGM_EDGE')
    path = tracker._frozen_file(test, tmp_path)
    path.write_text(json.dumps({'test': 'SGM_EDGE', 'pass': True}))
    reading = tracker._frozen_reading(test, tmp_path)
    assert reading.state == '殘缺' and not reading.valid and '舊格式，未能重驗' in reading.note()


def test_frozen_rc_rejects_incomplete_evidence_and_version_mismatch(tmp_path):
    import json
    import nba_forward_tracker as tracker
    rc = next(t for t in tracker.FORWARD_TESTS if t.test == 'RC')
    path = tracker._frozen_file(rc, tmp_path)
    path.write_text(json.dumps({'test': 'RC', 'pass': True, 'ci95': [0]}))
    assert not tracker._frozen_reading(rc, tmp_path).valid
    mp = next(t for t in tracker.FORWARD_TESTS if t.test == 'MP')
    path = tracker._frozen_file(mp, tmp_path, 'model-a')
    path.write_text(json.dumps({'test': 'MP', 'probability_model_id': 'model-b', 'pass': True}))
    assert tracker._frozen_reading(mp, tmp_path, 'model-a').state == '版本唔同'
