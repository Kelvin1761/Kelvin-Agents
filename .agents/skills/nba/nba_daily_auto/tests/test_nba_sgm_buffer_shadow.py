import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nba_sgm_buffer_shadow import combinations, select_legs, select_quoted, rank_for_quotes, quote_ranked


def leg(player, mu=8, ratio=1, line=5):
    return {'player': player, 'market': 'pts', 'line': line, 'side': 'over', 'p_final': .8,
            'probability_model_id': 'nba_engine:ms2:test', 'minutes_ratio': ratio,
            'explain': {'expect': {'mu': mu}}, 'signed_buffer': 3, 'price': 1.8}


def test_select_requires_ratio_buffer_and_median():
    a, b, c = leg('A'), leg('B', ratio=None), leg('C', mu=5.5)
    selected = select_legs({'legs': [a, b, c]})
    assert [x['player'] for x in selected] == ['A']
    assert selected[0]['signed_buffer'] == 3
    assert selected[0]['nb_median'] > 5


def test_combinations_reject_same_player():
    assert len(list(combinations([leg('A'), leg('A', line=4), leg('B')]))) == 2


def test_ev_caps_and_no_leg_overlap():
    rows = [{'game_tag': 'game', 'legs': [leg(str(i)), leg(str(i + 1))], 'price': 2} for i in range(5)]
    rows += [{'game_tag': str(i), 'legs': [leg('A'), leg('B')], 'price': 2} for i in range(20)]
    rows += [{'game_tag': 'bad', 'legs': [leg('A'), leg('B')], 'price': 1.01},
             {'game_tag': 'missing', 'legs': [leg('A'), leg('B')], 'price': None}]
    chosen = select_quoted(rows, {1: 0, 2: 0, 3: 0})
    assert len(chosen) == 10
    assert all(x['ev_adj'] > 0 for x in chosen)
    assert all(x['game_tag'] not in ('bad', 'missing') for x in chosen)
    game = select_quoted(rows[:5], {1: 0, 2: 0, 3: 0})
    assert len(game) == 2
    assert not ({x['player'] for x in game[0]['legs']} & {x['player'] for x in game[1]['legs']})


def test_adjustment_controls_eligibility_and_keeps_raw_ev():
    row = {'game_tag': 'g', 'legs': [leg('A'), leg('B')], 'price': 1.6}
    assert select_quoted([row], {1: 0, 2: 0, 3: -.02}) == []
    selected = select_quoted([row], {1: 0, 2: 0, 3: 0})
    assert selected[0]['ev_raw'] > 0 and selected[0]['ev_adj'] > 0


def test_rank_limits_quotes_and_timeout_is_recorded():
    legs = [leg(str(i)) for i in range(5)]
    calibration = {1: 0, 2: 0, 3: 0}
    assert len(rank_for_quotes(legs, calibration)) == 4
    times = iter([0, 61, 61, 61, 61])
    rows = quote_ranked({}, legs, calibration, clock=lambda: next(times))
    assert [r['status'] for r in rows] == ['quote_timeout'] * 4


def test_forward_does_not_skip_unsettled_day_and_includes_checkpoint_day(tmp_path):
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_buffer/forward_eval.py'
    spec = importlib.util.spec_from_file_location('buffer_eval', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = []
    for day, n in [('2026-12-22', 99), ('2026-12-23', 2), ('2026-12-24', 2)]:
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(n):
            rows.append({'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'})
            if day != '2026-12-23' or i != 0:
                rows.append({'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1})
    assert module.status(rows=rows)[module.TEST]['bets'] == 99
    rows.append({'row_type': 'settlement', 'day': '2026-12-23', 'ticket_id': '0', 'outcome': 'miss', 'pnl': -1})
    result = module.evaluate(rows=rows, out_dir=tmp_path, baseline=[{'day': '2026-12-22', 'live': [{'pnl': 0}]}])[module.TEST]
    assert result['progress']['bets'] == 101
    assert result['cutoff'] == '2026-12-23'
    assert result['baseline_bets'] == 1


def test_settle_verified_tickets_and_idempotency(tmp_path, monkeypatch):
    import json
    import nba_market_ledger
    import nba_sgm_buffer_shadow as shadow
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard/backend'))
    from services import nba_tracking
    folder = tmp_path / 'forward'
    folder.mkdir()
    path = folder / 'sgm_buffer_v1.jsonl'
    decisions = [{'row_type': 'decision', 'status': 'selected', 'day': '2026-12-22',
                  'game_tag': 'A_B', 'ticket_id': 'x', 'legs': [leg('A'), leg('B')], 'price': 2}]
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    ledger_rows = [dict(row_type='settlement', target_date='2026-12-22', game_tag='A_B',
                        player=n, market='pts', line=5, side='over', outcome=o, results_sha256='sha')
                   for n, o in [('A', 'hit'), ('B', 'void')]]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *args: ledger_rows)
    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda row: True)
    assert shadow.settle('2026-12-22', tmp_path, tmp_path) == 1
    assert shadow.settle('2026-12-22', tmp_path, tmp_path) == 0
    result = json.loads(path.read_text().splitlines()[-1])
    assert result['outcome'] == 'void' and result['pnl'] is None


def test_record_snapshot_and_reject_replay(tmp_path, monkeypatch):
    import hashlib
    import json
    from datetime import datetime, timezone
    import nba_sgm_buffer_shadow as shadow
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    files = {
        'Game_A_B_Full_Analysis.md.market_legs.json': {'legs': [leg('A'), leg('B')]},
        'Sportsbet_Odds_A_B.json': {'event_start_time': '2026-12-22T06:00:00+00:00'},
    }
    entries = []
    for name, value in files.items():
        data = json.dumps(value).encode()
        (snap / name).write_bytes(data)
        entries.append({'name': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    manifest = {'created_at': '2026-12-21T10:00:00+00:00', 'snapshot_role': 'production',
                'target_date': '2026-12-22', 'game_tags': ['A_B'], 'files': entries}
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(shadow, 'quote_ranked', lambda odds, legs, calibration, **kwargs:
                        [{'legs': legs, 'status': 'quoted', 'price': 2, 'quote': {'decimal_odds': 2}}])
    now = datetime(2026, 12, 21, 10, 2, tzinfo=timezone.utc)
    assert shadow.record('2026-12-22', snap, tmp_path, now=now) == 'recorded'
    assert shadow.record('2026-12-22', snap, tmp_path, now=now) == 'already_recorded'
    rows = [json.loads(x) for x in (tmp_path / 'forward/sgm_buffer_v1.jsonl').read_text().splitlines()]
    assert [x['row_type'] for x in rows] == ['snapshot', 'quote_attempt', 'decision']
    assert rows[-1]['ev_raw'] > 0 and rows[-1]['ev_adj'] > 0


def test_dashboard_reads_settlement_without_mixing_other_records(tmp_path):
    import json
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard/backend'))
    from services.nba_tracking import _sgm_buffer_records
    folder = tmp_path / 'forward'
    folder.mkdir()
    rows = [{'row_type': 'decision', 'day': '2026-12-22', 'ticket_id': 'x', 'status': 'selected', 'game_tag': 'A_B', 'price': 2, 'p_joint': .7, 'p_joint_adj': .7, 'ev_raw': .4, 'ev_adj': .4, 'legs': [{**leg('A'), 'nb_median': 8}]},
            {'row_type': 'settlement', 'day': '2026-12-22', 'ticket_id': 'x', 'outcome': 'hit', 'pnl': 1}]
    (folder / 'sgm_buffer_v1.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    result = _sgm_buffer_records([tmp_path])
    assert len(result) == 1 and result[0]['state'] == 'won' and result[0]['profit'] == 1
    assert _sgm_buffer_records([tmp_path, tmp_path]) == []


def test_quotes_only_four_candidates_with_validity_gate(monkeypatch):
    from types import SimpleNamespace
    import nba_sgm_quote
    seen = []
    monkeypatch.setattr(nba_sgm_quote, 'quote_valid', lambda q, odds, legs, **kwargs: q['status'] == 'ok')
    def fake_quote(odds, group, **kwargs):
        seen.append(group)
        return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 2})
    rows = quote_ranked({}, [leg(str(i)) for i in range(5)], {1: 0, 2: 0, 3: 0}, quote=fake_quote)
    assert len(seen) == 4 and len(rows) == 4
    assert all(row['status'] == 'quoted' and row['price'] == 2 for row in rows)


def test_duplicate_sidecar_legs_are_not_candidates():
    a = leg('A')
    assert select_legs({'legs': [a, dict(a), leg('B')]})[0]['player'] == 'B'


def test_missing_day_stops_and_missing_baseline_does_not_block(tmp_path, monkeypatch):
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_buffer/forward_eval.py'
    spec = importlib.util.spec_from_file_location('buffer_eval_missing', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    rows = []
    for day in ('2026-12-22', '2026-12-24'):
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(100):
            rows += [{'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'},
                     {'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1}]
    assert len(module.completed_days(rows)) == 1
    monkeypatch.setattr(module, '_baseline', lambda *a: ([], {'skipped': [{'day': '2026-12-22'}]}))
    result = module.evaluate(rows=rows, out_dir=tmp_path)[module.TEST]
    assert result['baseline_missing'] and result['roi'] == 1 and result['baseline_roi'] is None


def test_lock_timeout_and_settlement_rounding(tmp_path, monkeypatch):
    import fcntl, json
    import nba_sgm_buffer_shadow as shadow
    folder = tmp_path / 'forward'; folder.mkdir()
    path = folder / 'sgm_buffer_v1.jsonl'; path.write_text('')
    with (folder / '.sgm_buffer_v1.lock').open('a') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = shadow._acquire_lock
        monkeypatch.setattr(shadow, '_acquire_lock', lambda lock: original(lock, timeout=0))
        assert shadow.settle('2026-12-22', tmp_path, tmp_path) == 'lock_timeout'
    from services.nba_tracking import settle_sgm
    assert settle_sgm(2.3456, ['won', 'won']) == ('won', 1.35)


def test_malformed_shadow_rows_are_skipped(tmp_path, caplog):
    import json
    from services.nba_tracking import _sgm_buffer_records
    folder = tmp_path / 'forward'; folder.mkdir()
    (folder / 'sgm_buffer_v1.jsonl').write_text('null\n{}\n' + json.dumps(
        {'row_type': 'decision', 'day': '2026-12-22', 'ticket_id': 'a', 'status': 'selected', 'game_tag': 'A_B', 'price': 2, 'p_joint': .7, 'p_joint_adj': .7, 'ev_raw': .4, 'ev_adj': .4, 'legs': [{**leg('A'), 'nb_median': 8}]}) + '\n')
    assert len(_sgm_buffer_records([tmp_path])) == 1
    assert 'malformed' in caplog.text


def test_calibration_cutoff():
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_buffer/calibration.py'
    spec = importlib.util.spec_from_file_location('buffer_calibration_test', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    assert module.before_cutoff({'settled_at': '2026-12-21T12:59:59Z'})
    assert not module.before_cutoff({'settled_at': '2026-12-21T13:00:00Z'})
    assert not module.before_cutoff({'settled_at': None})


def test_shadow_runs_after_production_publication():
    import inspect, nba_daily_schedule
    source = inspect.getsource(nba_daily_schedule.run_pregame)
    assert source.index('_sgm_buffer_after_publish(') > source.index('_send_featured_card(')
    assert source.index('_sgm_buffer_after_publish(') > source.index('_deploy("NBA Wong Choi scheduled pregame"')


def test_shadow_timeout_and_redeploy(monkeypatch, tmp_path):
    import subprocess
    import nba_daily_schedule as schedule
    class Log:
        def __init__(self): self.calls = []
        def step(self, *args, **kwargs): self.calls.append((args, kwargs))
    log = Log(); deployments = []
    monkeypatch.setattr(schedule, '_deploy', lambda *args: deployments.append(args) or 'ok')
    def timeout(*args, **kwargs):
        assert kwargs['timeout'] == 600
        raise subprocess.TimeoutExpired(args[0], 600)
    monkeypatch.setattr(schedule.subprocess, 'run', timeout)
    schedule._sgm_buffer_after_publish('2026-12-22', tmp_path, tmp_path, log)
    assert log.calls[0][0] == ('sgm_buffer_record', 'shadow_timeout')
    assert not deployments
    from types import SimpleNamespace
    monkeypatch.setattr(schedule.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='recorded\n'))
    schedule._sgm_buffer_after_publish('2026-12-22', tmp_path, tmp_path, log)
    assert len(deployments) == 2


def test_failed_seal_stops_progress_and_reports_day():
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_buffer/forward_eval.py'
    spec = importlib.util.spec_from_file_location('buffer_eval_failed', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    for partial in (False, True):
        rows = [{'row_type':'snapshot', 'day':'2026-12-22'},
                {'row_type':'skipped', 'day':'2026-12-22', 'game_tag':'A', 'reason':'snapshot_integrity_failed'}]
        if partial:
            rows += [{'row_type':'decision','day':'2026-12-22','ticket_id':str(i),'status':'selected'} for i in range(100)]
            rows += [{'row_type':'settlement','day':'2026-12-22','ticket_id':str(i),'outcome':'hit','pnl':1} for i in range(100)]
        result = module.status(rows=rows)[module.TEST]
        assert result['bets'] == 0 and not result['ready']
        assert result['blocked_day'] == '2026-12-22' and result['reason'] == 'snapshot_incomplete'


def test_rest_day_cache_bridges_missing_date(tmp_path):
    import importlib.util, json
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_sgm_buffer/forward_eval.py'
    spec = importlib.util.spec_from_file_location('buffer_eval_rest', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    base = tmp_path / 'research/featured_shadow'; base.mkdir(parents=True)
    (base / '2026-12-23.schedule.json').write_text(json.dumps({'date': '2026-12-23', 'source': 'espn_two_us_dates', 'reachable': True, 'game_tags': []}))
    rows = [{'row_type': 'snapshot', 'day': day} for day in ('2026-12-22', '2026-12-24')]
    assert [x['day'] for x in module.completed_days(rows, tmp_path)] == ['2026-12-22', '2026-12-24']


def test_dashboard_baseline_includes_days_after_last_shadow_ticket(tmp_path, monkeypatch):
    import importlib.util
    from services import nba_tracking
    forward = tmp_path / 'forward'; forward.mkdir()
    (forward / 'sgm_buffer_v1.jsonl').write_text('')
    original = importlib.util.module_from_spec
    def module_from_spec(spec):
        module = original(spec)
        if spec.name == 'nba_sgm_buffer_dashboard_eval':
            class Loader:
                def exec_module(self, m):
                    m.START = '2026-12-22'
                    m._baseline = lambda *args: ([{'day':'2026-12-23','live':[{'win':True,'pnl':1}]}], {'pending':[], 'skipped':[]})
            spec.loader = Loader()
        return module
    monkeypatch.setattr(importlib.util, 'module_from_spec', module_from_spec)
    baseline = nba_tracking._sgm_buffer_baseline([tmp_path], tmp_path, [{'day':'2026-12-22'}])
    assert baseline['days'] == [{'day':'2026-12-23','bets':1,'wins':1,'profit':1}]


def test_return3_selection_and_ev_preserve_v1():
    import json
    from nba_engine.slips.joint import outcomes
    from nba_bonus_sgm import REFUND
    legs = [leg(str(i)) for i in range(5)]
    calibration = {1: 0, 2: 0, 3: 0}
    assert all(len(group) == 3 for group in combinations(legs, return3=True))
    assert all(len(group) == 3 for group in rank_for_quotes(legs, calibration, return3=True))
    row = {'game_tag': 'g', 'legs': legs[:3], 'price': 1.8}
    result = select_quoted([row], calibration, return3=True)[0]
    win, one, _ = outcomes([.8] * 3)
    assert abs(result['ev_adj_return'] - (win * 1.8 + one * REFUND - 1)) < 1e-12
    assert result['ev_adj'] < 0 and result['ev_adj_return'] > 0
    assert json.dumps(select_quoted([row], calibration), sort_keys=True) == json.dumps(select_quoted([row], calibration, return3=False), sort_keys=True)


def test_return3_settlement_results(tmp_path, monkeypatch):
    import json
    import nba_market_ledger
    import nba_sgm_buffer_shadow as shadow
    from services import nba_tracking
    folder = tmp_path / 'forward'; folder.mkdir()
    path = folder / 'sgm_buffer_return3_v1.jsonl'
    decisions = [dict(row_type='decision', status='selected', day='2026-12-22', game_tag='A_B', ticket_id=str(i),
                      legs=[leg(f'{i}-{j}') for j in range(3)], price=2) for i in range(4)]
    path.write_text(''.join(json.dumps(r)+'\n' for r in decisions))
    outcomes = [('hit','hit','hit'), ('hit','hit','miss'), ('miss','miss','hit'), ('void','miss','hit')]
    rows = [dict(row_type='settlement', target_date='2026-12-22', game_tag='A_B', player=f'{i}-{j}', market='pts', line=5,
                 side='over', outcome=o, results_sha256='sha') for i, group in enumerate(outcomes) for j,o in enumerate(group)]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *args: rows)
    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda row: True)
    assert shadow.settle('2026-12-22', tmp_path, tmp_path, return3=True) == 4
    results = [json.loads(x) for x in path.read_text().splitlines()][4:]
    assert [r['outcome'] for r in results] == ['hit','miss','miss','void']
    assert [r['pnl'] for r in results] == [1, -.30000000000000004, -1, None]
    assert [r['refund_triggered'] for r in results] == [False, True, False, False]


def test_return3_tracker_registration():
    from nba_forward_tracker import FORWARD_TESTS
    assert any(t.key == 'sgm_return3' for t in FORWARD_TESTS)


def test_return3_failure_does_not_block_v1_settlement(monkeypatch):
    import nba_daily_schedule as schedule
    import nba_sgm_buffer_shadow as shadow
    calls = []
    class Log:
        def step(self, *args, **kwargs): calls.append(args)
    def settle(*args, **kwargs):
        if kwargs.get('return3'):
            raise RuntimeError('return3 failure')
        return 1
    monkeypatch.setattr(shadow, 'settle', settle)
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: Path('/tmp'))
    schedule._sgm_buffer_step('2026-12-22', Log())
    assert ('sgm_buffer_settle', 'ok') in calls
    assert ('sgm_return3_settle', 'failed') in calls
