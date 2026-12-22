import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 單獨跑都搵到 nba_daily_schedule
from nba_daily_auto import nba_ou_sgm as ou  # noqa: E402


def _sidecar_leg(player, market='pts', line=11, p_final=.65, mu=13, ratio=1):
    return {
        'player': player,
        'team': 'X',
        'market': market,
        'line': line,
        'p_final': p_final,
        'availability': 'ok',
        'probability_model_id': 'nba_engine:ms2m3:x',
        'minutes_ratio_m3': ratio,
        'explain': {'expect': {'mu': mu}},
    }


def _ou_leg(player, side='over', line=10.5, p_model=.5, price=2.0, market='pts', edge=.1, buffer=2.0):
    return {
        'player': player,
        'team': 'X',
        'market': market,
        'stat': 'PTS',
        'ou_line': line,
        'side': side,
        'price': price,
        'p_model': p_model,
        'p_fair': round(p_model - edge, 4),
        'edge': edge,
        'signed_buffer': buffer,
        'nb_median': 13 if side == 'over' else 8,
    }


def test_candidates_and_buffers():
    odds = {'player_props_two_way': {'points': {'A': {'10.5': {'over': 2, 'under': 2}}}}}
    leg = _sidecar_leg('A')
    buffer = ou.legs_for_arm(odds, {'legs': [leg]}, ou.BUFFER)
    value = ou.legs_for_arm(odds, {'legs': [leg]}, ou.VALUE)
    assert len(buffer) == len(value) == 1
    assert buffer[0]['side'] == value[0]['side'] == 'over'
    assert buffer[0]['signed_buffer'] == 2.5
    assert value[0]['p_fair'] == .5 and value[0]['edge'] == .15
    assert not ou.legs_for_arm(odds, {'legs': [leg, leg]}, ou.VALUE)


def test_under_candidates_and_value_filters():
    odds = {
        'player_props_two_way': {
            'points': {
                'U': {'10.5': {'over': 2.0, 'under': 2.0}},
                'High': {'10.5': {'over': 2.0, 'under': 3.5}},
                'EdgeLow': {'10.5': {'over': 2.0, 'under': 2.0}},
            }
        }
    }
    legs = [
        _sidecar_leg('U', line=11, p_final=.35, mu=8.0),
        _sidecar_leg('High', line=11, p_final=.30, mu=8.0),
        _sidecar_leg('EdgeLow', line=11, p_final=.48, mu=8.0),
    ]
    buf = {x['player']: x for x in ou.legs_for_arm(odds, {'legs': legs}, ou.BUFFER)}
    val = {x['player']: x for x in ou.legs_for_arm(odds, {'legs': legs}, ou.VALUE)}
    assert buf['U']['side'] == 'under' and buf['U']['signed_buffer'] == 2.5
    assert 'U' in val
    assert 'High' not in val  # price 3.5 > featured.MAX_PRICE (3.0)
    assert 'EdgeLow' not in val  # under edge 0.02 < featured.MIN_EDGE (0.05)


def test_quoted_value_and_return_are_distinct():
    legs = [_ou_leg(n) for n in 'ABC']
    item = {'legs': legs, 'game_tag': 'X_Y', 'price': 7}
    # 計退款先係正、普通 EV 係負 → v2 唔出（Kelvin 2026-12-22）
    assert not ou.select_quoted([item], ou.BUFFER)
    result = ou.select_quoted([{**item, 'price': 9}], ou.BUFFER)
    assert len(result) == 1
    assert result[0]['p_win'] == .125
    assert result[0]['p_one_miss'] == .375
    assert result[0]['ev'] == .125
    assert abs(result[0]['ev_return'] - .3875) < 1e-9
    assert not ou.select_quoted([item], ou.VALUE)
    assert len(ou.ranked_groups(legs, ou.BUFFER)) == 1


def test_caps_two_per_game_no_overlap_max_ten():
    items = []
    for i in range(6):
        legs = [_ou_leg(f'G{i}_{c}', p_model=.65, price=2.0) for c in 'ABC']
        items.append({'game_tag': 'GAME1', 'legs': legs, 'price': 8.0})
    for g in range(2, 15):
        legs = [_ou_leg(f'P{g}_{c}', p_model=.65, price=2.0) for c in 'ABC']
        items.append({'game_tag': f'GAME{g}', 'legs': legs, 'price': 8.0})
    g1_only = ou.select_quoted(items[:6], ou.VALUE)
    assert len(g1_only) == 2
    assert not ({l['player'] for l in g1_only[0]['legs']} & {l['player'] for l in g1_only[1]['legs']})
    assert len(ou.select_quoted(items, ou.VALUE)) == 10
    # v2 高緩衝：唔限每場／每晚張數，但同場腳唔重複
    assert len(ou.select_quoted(items, ou.BUFFER)) == 19
    overlap = {'game_tag': 'GAME2', 'legs': [items[6]['legs'][0], _ou_leg('N1', p_model=.65), _ou_leg('N2', p_model=.65)], 'price': 7.9}
    assert len(ou.select_quoted(items + [overlap], ou.BUFFER)) == 19


def test_buffer_groups_are_three_leg_disjoint_and_uncapped():
    legs = [_ou_leg(f'P{i}', p_model=.6 + i / 1000, price=2.0) for i in range(17)]
    groups = ou.ranked_groups(legs, ou.BUFFER)
    assert len(groups) == 5 and all(len(g) == 3 for g in groups)
    assert len({l['player'] for g in groups for l in g}) == 15
    assert not ou.ranked_groups([_ou_leg(n, p_model=.4, price=2.0) for n in 'ABC'], ou.BUFFER)
    assert not ou.ranked_groups(legs[:2], ou.BUFFER)


def test_verified_settlement():
    legs = [{'ou_line': 10.5, 'side': 'over'}, {'ou_line': 3.5, 'side': 'under'}, {'ou_line': 2.5, 'side': 'over'}]
    rows = [{'actual': 11}, {'actual': 3}, {'actual': 3}]
    assert ou.settle_verified(6, legs, rows) == ('won', 5)
    rows[1]['actual'] = 4
    state, pnl = ou.settle_verified(6, legs, rows)
    assert (state, pnl) == ('lost', -1)  # 普通 ROI：退款唔計
    rows[0]['actual'] = 10
    assert ou.settle_verified(6, legs, rows) == ('lost', -1)
    rows[0] = {'outcome': 'void'}
    assert ou.settle_verified(6, legs, rows) == ('void', 0)
    rows[0] = {'actual': None}
    assert ou.settle_verified(6, legs, rows) == ('pending', None)


def test_quote_ranked_limits_four_and_handles_timeout_and_validity(monkeypatch):
    import nba_sgm_quote
    legs = [_ou_leg(n, p_model=.6, price=2.0) for n in 'ABCDE']
    seen = []
    monkeypatch.setattr(nba_sgm_quote, 'quote_valid', lambda q, odds, grp, **kw: q.get('status') == 'ok')

    def fake_quote(odds, group, **kw):
        seen.append(group)
        return SimpleNamespace(quote={'status': 'ok', 'decimal_odds': 5.0})

    assert len(ou.quote_ranked({}, legs, ou.BUFFER, quote=fake_quote)) == 1
    seen.clear()
    rows = ou.quote_ranked({}, legs, ou.VALUE, quote=fake_quote)
    assert len(seen) == 4 and len(rows) == 4
    assert all(r['status'] == 'quoted' and r['price'] == 5.0 for r in rows)

    ticks = iter([0, 61, 61, 61, 61])
    timed = ou.quote_ranked({}, legs, ou.VALUE, clock=lambda: next(ticks))
    assert [r['status'] for r in timed] == ['quote_timeout'] * 4


def test_record_separate_files_idempotent_and_event_id(tmp_path, monkeypatch):
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    odds = {
        'sportsbet_event_id': 998877,
        'event_start_time': '2026-12-23T06:00:00+00:00',
        'player_props_two_way': {
            'points': {
                'A': {'10.5': {'over': 2.0, 'under': 2.0}},
                'B': {'10.5': {'over': 2.0, 'under': 2.0}},
                'C': {'10.5': {'over': 2.0, 'under': 2.0}},
            }
        },
    }
    sidecar = {'legs': [_sidecar_leg('A'), _sidecar_leg('B'), _sidecar_leg('C', p_final=.35, mu=8.0)]}
    files = {
        'Game_X_Y_Full_Analysis.md.market_legs.json': sidecar,
        'Sportsbet_Odds_X_Y.json': odds,
    }
    entries = []
    for name, value in files.items():
        data = json.dumps(value).encode()
        (snap / name).write_bytes(data)
        entries.append({'name': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    manifest = {
        'created_at': '2026-12-22T10:00:00+00:00',
        'snapshot_role': 'production',
        'target_date': '2026-12-23',
        'game_tags': ['X_Y'],
        'files': entries,
    }
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(
        ou,
        'quote_ranked',
        lambda _odds, legs, _arm, **kw: [{'legs': legs, 'status': 'quoted', 'price': 6.0, 'quote': {'decimal_odds': 6.0}}],
    )
    now = datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc)
    for arm in (ou.BUFFER, ou.VALUE):
        assert ou.record('2026-12-23', snap, tmp_path, arm, now=now) == 'recorded'
        assert ou.record('2026-12-23', snap, tmp_path, arm, now=now) == 'already_recorded'
    buf_rows = [json.loads(line) for line in (tmp_path / 'forward/ou_sgm_buffer_v2.jsonl').read_text().splitlines()]
    val_rows = [json.loads(line) for line in (tmp_path / 'forward/ou_sgm_value_v1.jsonl').read_text().splitlines()]
    assert buf_rows[-1]['sportsbet_event_id'] == '998877'
    assert val_rows[-1]['sportsbet_event_id'] == '998877'
    assert [l['side'] for l in buf_rows[-1]['legs']] == ['over', 'over', 'under']
    assert buf_rows[-1]['arm'] == ou.BUFFER and val_rows[-1]['arm'] == ou.VALUE


def test_settle_three_outcomes_void_and_idempotency(tmp_path, monkeypatch):
    from nba_daily_auto import nba_market_ledger
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard/backend'))
    from services import nba_tracking

    folder = tmp_path / 'forward'
    folder.mkdir()
    path = folder / 'ou_sgm_buffer_v2.jsonl'
    legs = [_ou_leg('A', 'over', 10.5), _ou_leg('B', 'under', 3.5), _ou_leg('C', 'over', 2.5)]
    decisions = [
        {'row_type': 'decision', 'status': 'selected', 'arm': ou.BUFFER, 'day': '2026-12-23',
         'game_tag': 'X_Y', 'ticket_id': 't1', 'legs': legs, 'price': 6.0},
    ]
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))

    def ledger_for(actuals, outcomes=None):
        outcomes = outcomes or {}
        return [
            {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
             'player': name, 'market': 'pts', 'line': 11, 'side': 'over',
             'actual': val, 'outcome': outcomes.get(name, 'hit'), 'results_sha256': 'a' * 64}
            for name, val in actuals.items()
        ]

    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda row: True)
    # One miss -> 普通損益 -1，另記 one_miss
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: ledger_for({'A': 11, 'B': 4, 'C': 3}))
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 1
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 0
    row = json.loads(path.read_text().splitlines()[-1])
    assert row['outcome'] == 'miss' and row['ticket_state'] == 'one_miss' and row['pnl'] == -1.0

    # Void -> outcome void, pnl None
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: ledger_for({'A': None, 'B': 3, 'C': 3}, {'A': 'void'}))
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 1
    row = json.loads(path.read_text().splitlines()[-1])
    assert row['outcome'] == 'void' and row['ticket_state'] == 'void' and row['pnl'] is None

    # Conflicting actuals stay pending
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    conflicting = ledger_for({'A': 11, 'B': 3, 'C': 3}) + [
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'A', 'market': 'pts', 'line': 12, 'side': 'over',
         'actual': 10, 'outcome': 'miss', 'results_sha256': 'b' * 64}
    ]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: conflicting)
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 0


def test_schedule_ou_sgm_isolation_and_order(monkeypatch, tmp_path):
    import inspect
    import nba_daily_schedule as schedule

    src = inspect.getsource(schedule.run_pregame)
    # Kelvin 2026-12-22：大細 SGM 要同其他單一齊出 → 主 deploy 之前開始同等候，之後先補發
    publish = src.index('_deploy("NBA Wong Choi scheduled pregame"')
    assert src.index('_start_paper_sgm(') < src.index('_wait_paper_sgm(') < src.index('_wait_side_slips(') < publish < src.index('_finish_paper_sgm(')

    class Log:
        def __init__(self):
            self.calls = []

        def step(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    # _ou_sgm_step isolates failure in one arm
    log2 = Log()
    seen = []

    def fake_settle(_day, _analysis, _ledger, arm):
        seen.append(arm)
        if arm == ou.BUFFER:
            raise RuntimeError('boom')
        return 2

    from nba_daily_auto import nba_ou_sgm_ladbrokes
    monkeypatch.setattr(ou, 'settle', fake_settle)
    monkeypatch.setattr(nba_ou_sgm_ladbrokes, 'settle', lambda *a: seen.append('ladbrokes') or 0)
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    schedule._ou_sgm_step('2026-12-23', log2)
    assert seen == [ou.OVER, ou.BUFFER, 'ladbrokes']
    assert [c[0] for c in log2.calls] == [('ou_sgm_over_settle', 'ok'), ('ou_sgm_buffer_settle', 'failed'), ('ou_sgm_ladbrokes_settle', 'ok')]


def test_forward_evaluator_checkpoint_and_bootstrap(tmp_path):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_eval_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = []
    for day, n in [('2026-12-23', 99), ('2026-12-24', 2), ('2026-12-25', 1)]:
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(n):
            rows.append({'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'})
            if day != '2026-12-24' or i != 0:
                rows.append({'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1.0})
    state = mod.status(rows={'OU_SGM_BUFFER': rows})['OU_SGM_BUFFER']
    assert state['bets'] == 99
    assert state['baseline_reference'] is None
    rows.append({'row_type': 'settlement', 'day': '2026-12-24', 'ticket_id': '0', 'outcome': 'miss', 'pnl': -0.3})
    result = mod.evaluate(
        rows={'OU_SGM_BUFFER': rows},
        only='OU_SGM_BUFFER',
        out_dir=tmp_path,
        baseline=[{'day': '2026-12-23', 'live': [{'pnl': 0.0}]}],
    )['OU_SGM_BUFFER']
    assert result['progress']['bets'] == 101
    assert result['cutoff'] == '2026-12-24'
    assert result['frozen'] is True
    assert len(result['ci95']) == 2
    ref = result['baseline_reference']
    assert ref['label'] == '參考・唔凍結'
    assert ref['cutoff'] == '2026-12-24'
    assert ref['baseline_bets'] == 1
    assert ref['baseline_roi'] == 0.0
    assert ref['roi_difference'] == result['roi']
    assert len(ref['difference_ci95']) == 2
    saved = json.loads((tmp_path / 'EXP-20261222-07-OU_SGM_BUFFER-result.json').read_text(encoding='utf-8'))
    assert saved['frozen'] is True
    assert saved['cutoff'] == '2026-12-24'
    assert saved['roi'] == result['roi']
    assert saved['ci95'] == result['ci95']
    for key in ('baseline_bets', 'baseline_roi', 'baseline_missing', 'baseline_reference', 'roi_difference', 'difference_ci95'):
        assert key not in saved


def test_settle_void_with_missing_leg_and_wrong_day_or_outcome(tmp_path, monkeypatch):
    from nba_daily_auto import nba_market_ledger
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'Horse_Racing_Dashboard/backend'))
    from services import nba_tracking

    folder = tmp_path / 'forward'
    folder.mkdir()
    path = folder / 'ou_sgm_buffer_v2.jsonl'
    legs_void_missing = [_ou_leg('A', 'over', 10.5), _ou_leg('B', 'under', 3.5), _ou_leg('C', 'over', 2.5)]
    legs_ok = [_ou_leg('D', 'over', 10.5), _ou_leg('E', 'under', 3.5), _ou_leg('F', 'over', 2.5)]
    decisions = [
        {'row_type': 'decision', 'status': 'selected', 'arm': ou.BUFFER, 'day': '2026-12-23',
         'game_tag': 'X_Y', 'ticket_id': 't_void', 'legs': legs_void_missing, 'price': 6.0},
        {'row_type': 'decision', 'status': 'selected', 'arm': ou.BUFFER, 'day': '2026-12-23',
         'game_tag': 'X_Y', 'ticket_id': 't_ok', 'legs': legs_ok, 'price': 6.0},
    ]
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda row: True)
    # A is void, B is missing completely, C has actual; D/E/F are valid wins.
    rows = [
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'A', 'market': 'pts', 'actual': None, 'outcome': 'void', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'C', 'market': 'pts', 'actual': 3, 'outcome': 'hit', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'D', 'market': 'pts', 'actual': 11, 'outcome': 'hit', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'E', 'market': 'pts', 'actual': 3, 'outcome': 'hit', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'F', 'market': 'pts', 'actual': 3, 'outcome': 'hit', 'results_sha256': 'a' * 64},
    ]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: rows)
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 2
    settled = {r['ticket_id']: r for r in map(json.loads, path.read_text().splitlines()) if r['row_type'] == 'settlement'}
    assert settled['t_void']['outcome'] == 'void' and settled['t_void']['pnl'] is None
    assert settled['t_void']['leg_outcomes'] == [
        {'outcome': 'void', 'actual': None},
        {'outcome': 'pending', 'actual': None},
        {'outcome': 'won', 'actual': 3.0},
    ]
    assert settled['t_ok']['outcome'] == 'hit' and settled['t_ok']['pnl'] == 5.0

    # Wrong target_date or illegal outcome must be ignored.
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions[1:]))
    bad_rows = [
        {'row_type': 'settlement', 'target_date': '2026-12-22', 'game_tag': 'X_Y',
         'player': 'D', 'market': 'pts', 'actual': 11, 'outcome': 'hit', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'E', 'market': 'pts', 'actual': 3, 'outcome': 'unresolved', 'results_sha256': 'a' * 64},
        {'row_type': 'settlement', 'target_date': '2026-12-23', 'game_tag': 'X_Y',
         'player': 'F', 'market': 'pts', 'actual': 3, 'outcome': 'hit', 'results_sha256': 'a' * 64},
    ]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: bad_rows)
    assert ou.settle('2026-12-23', tmp_path, tmp_path, ou.BUFFER) == 0


def _paper_sgm(monkeypatch, tmp_path, responses, side_slips=None):
    import nba_daily_schedule as schedule

    deployed, commands, responses = [], [], list(responses)
    monkeypatch.setattr(schedule, '_deploy', lambda *a: deployed.append(a) or 'ok')

    def fake_run(command, **kwargs):
        assert kwargs['timeout'] == 600
        commands.append(command[2])
        item = responses.pop(0)
        if callable(item):
            item = item()
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(stdout=item + '\n')

    monkeypatch.setattr(schedule.subprocess, 'run', fake_run)
    return schedule, schedule._PaperSgmJob('2026-12-23', tmp_path, tmp_path, side_slips), deployed, commands


class _BrokenLog:
    def __init__(self):
        self.calls = []

    def step(self, step, status, **kwargs):
        self.calls.append((step, status))
        if status in ('shadow_timeout', 'late'):
            raise OSError('disk full')


def test_paper_sgm_finished_before_publish_needs_no_second_deploy(monkeypatch, tmp_path):
    waited = []
    side = SimpleNamespace(wait=lambda timeout: waited.append(timeout))
    schedule, job, deployed, commands = _paper_sgm(
        monkeypatch, tmp_path, ['recorded', subprocess.TimeoutExpired(['py'], 600), 'recorded', RuntimeError('x')], side)
    log = _BrokenLog()
    job.thread.start()
    schedule._wait_paper_sgm(job, log, timeout=10)
    job.published = len(job.done)
    schedule._finish_paper_sgm(job, tmp_path, log)
    # 一個失敗唔會阻住其他；Ladbrokes 版等側單鏈抓完盤口先行
    assert log.calls == [('ou_sgm_over_record', 'ok'), ('ou_sgm_buffer_record', 'shadow_timeout'),
                         ('ou_sgm_ladbrokes_record', 'ok'), ('sgm_buffer_record', 'failed')]
    assert waited == [900] and 's.OVER' in commands[0] and not deployed


def test_paper_sgm_late_ticket_is_published_once(monkeypatch, tmp_path):
    import threading
    gate = threading.Event()

    def late():
        gate.wait(10)
        return 'recorded'

    schedule, job, deployed, _ = _paper_sgm(monkeypatch, tmp_path, ['no_selections', late, 'recorded', 'recorded'])
    log = _BrokenLog()
    job.thread.start()
    schedule._wait_paper_sgm(job, log, timeout=0.3)
    assert log.calls == [('ou_sgm_over_record', 'ok'), ('paper_sgm', 'late')] and not deployed
    job.published = len(job.done)
    schedule._finish_paper_sgm(job, tmp_path, log, timeout=0.1)   # 收尾有上限，唔會霸住 production 鎖
    assert log.calls[-1] == ('paper_sgm', 'abandoned') and not deployed
    gate.set()
    schedule._finish_paper_sgm(job, tmp_path, log)
    assert len(deployed) == 1 and log.calls[-1] == ('paper_sgm_dashboard', 'ok')
    schedule._wait_paper_sgm(None, log)
    schedule._finish_paper_sgm(None, tmp_path, log)
    assert len(deployed) == 1


def test_late_ladbrokes_cross_quote_is_published(monkeypatch, tmp_path):
    schedule, job, deployed, _ = _paper_sgm(monkeypatch, tmp_path, ['recorded', 'recorded', 'no_selections', 'no_selections'])
    job.run()
    job.published = 2
    job.thread = SimpleNamespace(join=lambda t: None, is_alive=lambda: False)
    schedule._finish_paper_sgm(job, tmp_path, _BrokenLog())
    assert len(deployed) == 1


def test_forward_status_isolates_corrupt_jsonl(tmp_path):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_eval_isolate', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    forward = tmp_path / 'forward'
    forward.mkdir()
    (forward / 'ou_sgm_buffer_v2.jsonl').write_text('{bad json\n', encoding='utf-8')
    good_rows = [
        {'row_type': 'snapshot', 'day': '2026-12-23'},
        {'row_type': 'decision', 'day': '2026-12-23', 'ticket_id': 't1', 'status': 'selected'},
        {'row_type': 'settlement', 'day': '2026-12-23', 'ticket_id': 't1', 'outcome': 'hit', 'pnl': 2.0},
    ]
    (forward / 'ou_sgm_value_v1.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in good_rows), encoding='utf-8')

    states = mod.status(analysis=tmp_path)
    assert states['OU_SGM_BUFFER']['ready'] is False
    assert 'JSONDecodeError' in states['OU_SGM_BUFFER']['error']
    assert states['OU_SGM_VALUE']['bets'] == 1
    assert 'error' not in states['OU_SGM_VALUE']


def test_forward_evaluate_freezes_without_baseline_and_recomputes_reference(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_eval_freeze_independent', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = []
    for day, n in [('2026-12-23', 99), ('2026-12-24', 2)]:
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(n):
            rows.append({'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'})
            rows.append({'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1.0})

    result_file = tmp_path / 'EXP-20261222-07-OU_SGM_BUFFER-result.json'
    cutoff_file = tmp_path / 'EXP-20261222-07-OU_SGM_BUFFER-cutoff.json'

    # First run: baseline raises -> arm still freezes immediately, baseline_reference is None.
    def boom(*a):
        raise RuntimeError('baseline unavailable')

    monkeypatch.setattr(mod, '_baseline', boom)
    first = mod.evaluate(rows={'OU_SGM_BUFFER': rows}, only='OU_SGM_BUFFER', out_dir=tmp_path)['OU_SGM_BUFFER']
    assert first['cutoff'] == '2026-12-24'
    assert first['progress']['bets'] == 101
    assert first['roi'] == 1.0
    assert first['frozen'] is True
    assert first['baseline_reference'] is None
    assert result_file.exists()
    assert not cutoff_file.exists()
    frozen_bytes = result_file.read_text(encoding='utf-8')
    frozen_saved = json.loads(frozen_bytes)
    assert 'baseline_bets' not in frozen_saved
    assert 'baseline_roi' not in frozen_saved
    assert 'baseline_reference' not in frozen_saved
    assert 'roi_difference' not in frozen_saved

    # Second run: baseline empty -> frozen file untouched, baseline_reference still None.
    monkeypatch.setattr(mod, '_baseline', lambda *a: ([], {'pending': [], 'skipped': []}))
    second = mod.evaluate(rows={'OU_SGM_BUFFER': rows}, only='OU_SGM_BUFFER', out_dir=tmp_path)['OU_SGM_BUFFER']
    assert second['frozen'] is True
    assert second['baseline_reference'] is None
    assert result_file.read_text(encoding='utf-8') == frozen_bytes

    # Third run: extra day arrives AND baseline completes -> frozen file unchanged,
    # baseline_reference recomputed up to frozen cutoff (2026-12-24).
    rows.append({'row_type': 'snapshot', 'day': '2026-12-25'})
    rows.append({'row_type': 'decision', 'day': '2026-12-25', 'ticket_id': 'x', 'status': 'selected'})
    rows.append({'row_type': 'settlement', 'day': '2026-12-25', 'ticket_id': 'x', 'outcome': 'miss', 'pnl': -1.0})
    monkeypatch.setattr(
        mod, '_baseline',
        lambda *a: ([{'day': '2026-12-23', 'live': [{'pnl': 0.5}]}, {'day': '2026-12-25', 'live': [{'pnl': -1.0}]}],
                    {'pending': [], 'skipped': []}),
    )
    third = mod.evaluate(rows={'OU_SGM_BUFFER': rows}, only='OU_SGM_BUFFER', out_dir=tmp_path)['OU_SGM_BUFFER']
    assert third['cutoff'] == '2026-12-24'
    assert third['progress']['bets'] == 101
    assert third['roi'] == 1.0
    assert third['frozen'] is True
    ref = third['baseline_reference']
    assert ref['label'] == '參考・唔凍結'
    assert ref['cutoff'] == '2026-12-24'
    assert ref['baseline_bets'] == 1
    assert ref['baseline_roi'] == 0.5
    assert ref['roi_difference'] == 0.5
    assert len(ref['difference_ci95']) == 2
    assert result_file.read_text(encoding='utf-8') == frozen_bytes

    # Status also recomputes baseline_reference on the fly using arm cutoff.
    live_status = mod.status(rows={'OU_SGM_BUFFER': rows})['OU_SGM_BUFFER']
    assert live_status['bets'] == 101
    assert live_status['baseline_reference'] == ref
    monkeypatch.setattr(mod, '_baseline', boom)
    broken_status = mod.status(rows={'OU_SGM_BUFFER': rows})['OU_SGM_BUFFER']
    assert broken_status['bets'] == 101
    assert broken_status['baseline_reference'] is None


def test_forward_evaluate_explicit_empty_baseline_does_not_block_freeze(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_eval_empty_baseline', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = []
    for day, n in [('2026-12-23', 99), ('2026-12-24', 2)]:
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(n):
            rows.append({'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'})
            rows.append({'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1.0})

    called = []
    monkeypatch.setattr(mod, '_baseline', lambda *a: called.append(a) or ([], {}))
    result = mod.evaluate(
        rows={'OU_SGM_BUFFER': rows}, only='OU_SGM_BUFFER', out_dir=tmp_path, baseline=[],
    )['OU_SGM_BUFFER']
    assert called == []
    assert result['frozen'] is True
    assert result['cutoff'] == '2026-12-24'
    assert result['baseline_reference'] is None
    assert (tmp_path / 'EXP-20261222-07-OU_SGM_BUFFER-result.json').exists()
    assert not (tmp_path / 'EXP-20261222-07-OU_SGM_BUFFER-cutoff.json').exists()


@pytest.mark.parametrize('two_way,status,milestone,expected', [
    ({'points': {'A': {}}}, 'ok', {'points': {'A': {}}}, None),
    ({}, 'no_tabs', {'points': {'A': {}}}, 'Sportsbet 未開大細盤'),
    ({}, 'ok', {}, 'Sportsbet 未開大細盤'),
    ({}, 'failed', {'points': {'A': {}}}, '抓盤失敗'),
    ({'points': {'A': {}}}, 'skipped_live', {'points': {'A': {}}}, '暫停報價'),
    ({}, 'skipped_live', {}, '暫停報價'),
    ({'points': {'A': {}}}, 'partial', {'points': {'A': {}}}, '只抓到部分'),
])
def test_ou_coverage_notice_lists_every_missing_game(tmp_path, monkeypatch, two_way, status, milestone, expected):
    import nba_daily_schedule as schedule
    (tmp_path / 'Sportsbet_Odds_X_Y.json').write_text(json.dumps({
        'player_props_two_way': two_way, 'player_props': milestone, 'two_way_capture': {'group_api': status}}))
    sent, steps = [], []
    monkeypatch.setattr(schedule, 'notify_once', lambda key, text, **kw: sent.append((key, text, kw)) or {'status': 'sent'})
    log = SimpleNamespace(step=lambda *a, **k: steps.append((a, k)))
    schedule._ou_coverage_notice('2026-12-23', tmp_path, ['X_Y'], log)
    assert (len(sent) == 1 and expected in sent[0][1] and sent[0][2] == {'audience': 'primary'}) if expected else sent == []
    schedule._ou_coverage_notice('2026-12-23', tmp_path, ['X_Y', 'NO_FILE'], log)
    assert 'NO @ FILE' in sent[-1][1] and '冇盤口檔' in sent[-1][1]


def test_forward_counts_past_skipped_game_and_missing_day():
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_gap_eval', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    rows = [{'row_type': 'snapshot', 'day': d} for d in ('2026-12-23', '2026-12-25')]
    rows.append({'row_type': 'skipped', 'day': '2026-12-23', 'game_tag': 'A_B', 'reason': 'missing'})
    for i in range(100):
        rows += [{'row_type': 'decision', 'day': '2026-12-25', 'ticket_id': str(i), 'status': 'selected'},
                 {'row_type': 'settlement', 'day': '2026-12-25', 'ticket_id': str(i), 'outcome': 'miss', 'pnl': -1}]
    state = module.status(rows={'OU_SGM_BUFFER': rows}, baseline=[])['OU_SGM_BUFFER']
    assert state['ready'] and state['bets'] == 100
    assert state['missing_days'] == ['2026-12-24']
    assert state['skipped_games'] == [{'day': '2026-12-23', 'game_tag': 'A_B', 'reason': 'missing'}]
    unsettled = [r for r in rows if not (r['row_type'] == 'settlement' and r['ticket_id'] == '5')]
    assert not module.status(rows={'OU_SGM_BUFFER': unsettled}, baseline=[])['OU_SGM_BUFFER']['ready']


def test_over_arm_uses_only_overs_ranks_by_buffer_and_emits_one_per_game(monkeypatch):
    # 模型機率好低（EV 負）都照出；緩衝最高嗰組先
    legs = [_ou_leg(n, p_model=.3, price=1.8, buffer=b) for n, b in zip('ABCDEFGHIJKL', range(12, 0, -1))]
    groups = ou.ranked_groups(legs, ou.OVER)
    assert [[x['player'] for x in g] for g in groups] == [list('ABC'), list('DEF'), list('GHI')]
    items = [{'game_tag': tag, 'legs': g, 'price': price} for tag in ('A_B', 'C_D') for g, price in zip(groups, (1.99, 4.0, 9.0))]
    picked = ou.select_quoted(items, ou.OVER)
    assert [(x['game_tag'], x['price']) for x in picked] == [('A_B', 4.0), ('C_D', 4.0)] and all(x['ev'] < 0 for x in picked)
    assert not ou.select_quoted(items, ou.BUFFER)


def test_over_arm_filters_unders_with_same_buffer_rule(monkeypatch):
    picks = [_ou_leg('A'), _ou_leg('B', side='under', buffer=3.0), _ou_leg('C', buffer=.4)]
    monkeypatch.setattr(ou.featured, 'candidates', lambda odds, model: [{k: v for k, v in p.items() if k not in ('signed_buffer', 'nb_median')} for p in picks])
    monkeypatch.setattr(ou, 'signed_buffer', lambda pick, raw, require_ratio: next(p['signed_buffer'] for p in picks if p['player'] == pick['player']))
    monkeypatch.setattr(ou, 'nb_median', lambda mu, stat: 13 if mu > 10.5 else 5)
    assert [x['player'] for x in ou.legs_for_arm({}, {'legs': []}, ou.OVER)] == ['A']
    assert [x['player'] for x in ou.legs_for_arm({}, {'legs': []}, ou.BUFFER)] == ['A', 'B']


def test_over_arm_has_its_own_file_lock_and_checkpoint():
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_over_eval', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert len(set(ou.FILES.values())) == len(ou.ARMS) == len(set(ou.LOCKS.values()))
    assert mod.TESTS['OU_SGM_OVER'] == ('EXP-20261222-22', ou.FILES[ou.OVER])
    rows = [{'row_type': 'snapshot', 'day': '2026-12-23'}]
    for i in range(199):
        rows += [{'row_type': 'decision', 'day': '2026-12-23', 'ticket_id': str(i), 'status': 'selected'},
                 {'row_type': 'settlement', 'day': '2026-12-23', 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1.0}]
    states = mod.status(rows={'OU_SGM_OVER': rows, 'OU_SGM_BUFFER': rows}, baseline=[])
    assert not states['OU_SGM_OVER']['ready'] and states['OU_SGM_BUFFER']['ready']
    assert mod.evaluate(rows={'OU_SGM_OVER': rows}, only='OU_SGM_OVER', out_dir='/nonexistent', baseline=[])['OU_SGM_OVER']['status'] == 'not_ready'


def test_over_arm_tracker_summary_verdict_and_leg_roi(tmp_path):
    import nba_forward_tracker as tracker
    by = {t.test: t for t in tracker.FORWARD_TESTS}
    for name in ('OU_SGM_OVER', 'OU_SGM_LADBROKES', 'OU_SGM_BUFFER'):   # 每晚摘要唔可以拋錯
        assert '7/9 注' in tracker.summary_line({by[name].key: {'bets': 7, 'checkpoint': {'bets': 9}, 'ready': False}})
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_over_eval2', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = [{'row_type': 'snapshot', 'day': '2026-12-23'}]
    for i in range(200):
        rows += [{'row_type': 'decision', 'day': '2026-12-23', 'ticket_id': str(i), 'status': 'selected', 'legs': [{'price': 2.0}] * 3},
                 {'row_type': 'settlement', 'day': '2026-12-23', 'ticket_id': str(i), 'outcome': 'miss', 'pnl': -1.0,
                  'leg_outcomes': [{'outcome': 'won'}, {'outcome': 'lost'}, {'outcome': 'lost'}]}]
    result = mod.evaluate(rows={'OU_SGM_OVER': rows}, only='OU_SGM_OVER', out_dir=tmp_path, baseline=[])['OU_SGM_OVER']
    assert result['leg_roi']['legs'] == 600 and abs(result['leg_roi']['roi'] + 1 / 3) < 1e-9
    text = tracker._numbers(by['OU_SGM_OVER'], result)
    assert '200 張；ROI -100.0pp' in text and '單腳 600 隻 ROI -33.3pp' in text and 'None' not in text
    assert '建議停' in tracker._verdict(result)
    assert tracker._board_verdict(tracker._verdict(result)) == 'STOP'   # 總板同健康檢查要見到
    assert '未分到' in tracker._verdict({**result, 'ci95': [-.1, .2]}) and '下界 > 0' in tracker._verdict({**result, 'ci95': [.1, .2]})
    assert tracker._verdict({'test': 'OU_SGM_LADBROKES', 'frozen': True, 'ci95': [.1, .2]}) == '只報結果，由 Kelvin 決定'
