import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from nba_daily_auto import nba_ou_sgm as ou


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
    result = ou.select_quoted([item], ou.BUFFER)
    assert len(result) == 1
    assert result[0]['p_win'] == .125
    assert result[0]['p_one_miss'] == .375
    assert result[0]['ev'] == -.125
    assert abs(result[0]['ev_return'] - .1375) < 1e-9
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


def test_verified_settlement():
    legs = [{'ou_line': 10.5, 'side': 'over'}, {'ou_line': 3.5, 'side': 'under'}, {'ou_line': 2.5, 'side': 'over'}]
    rows = [{'actual': 11}, {'actual': 3}, {'actual': 3}]
    assert ou.settle_verified(6, legs, rows) == ('won', 5)
    rows[1]['actual'] = 4
    state, pnl = ou.settle_verified(6, legs, rows)
    assert state == 'lost' and abs(pnl + .3) < 1e-9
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

    rows = ou.quote_ranked({}, legs, ou.BUFFER, quote=fake_quote)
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
        'event_start_time': '2026-12-22T06:00:00+00:00',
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
        'created_at': '2026-12-21T10:00:00+00:00',
        'snapshot_role': 'production',
        'target_date': '2026-12-22',
        'game_tags': ['X_Y'],
        'files': entries,
    }
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(
        ou,
        'quote_ranked',
        lambda _odds, legs, _arm, **kw: [{'legs': legs, 'status': 'quoted', 'price': 6.0, 'quote': {'decimal_odds': 6.0}}],
    )
    now = datetime(2026, 12, 21, 10, 5, tzinfo=timezone.utc)
    for arm in (ou.BUFFER, ou.VALUE):
        assert ou.record('2026-12-22', snap, tmp_path, arm, now=now) == 'recorded'
        assert ou.record('2026-12-22', snap, tmp_path, arm, now=now) == 'already_recorded'
    buf_rows = [json.loads(line) for line in (tmp_path / 'forward/ou_sgm_buffer_v1.jsonl').read_text().splitlines()]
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
    path = folder / 'ou_sgm_buffer_v1.jsonl'
    legs = [_ou_leg('A', 'over', 10.5), _ou_leg('B', 'under', 3.5), _ou_leg('C', 'over', 2.5)]
    decisions = [
        {'row_type': 'decision', 'status': 'selected', 'arm': ou.BUFFER, 'day': '2026-12-22',
         'game_tag': 'X_Y', 'ticket_id': 't1', 'legs': legs, 'price': 6.0},
    ]
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))

    def ledger_for(actuals, outcomes=None):
        outcomes = outcomes or {}
        return [
            {'row_type': 'settlement', 'target_date': '2026-12-22', 'game_tag': 'X_Y',
             'player': name, 'market': 'pts', 'line': 11, 'side': 'over',
             'actual': val, 'outcome': outcomes.get(name, 'hit'), 'results_sha256': 'a' * 64}
            for name, val in actuals.items()
        ]

    monkeypatch.setattr(nba_tracking, '_verified_settlement', lambda row: True)
    # One miss -> -0.3
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: ledger_for({'A': 11, 'B': 4, 'C': 3}))
    assert ou.settle('2026-12-22', tmp_path, tmp_path, ou.BUFFER) == 1
    assert ou.settle('2026-12-22', tmp_path, tmp_path, ou.BUFFER) == 0
    row = json.loads(path.read_text().splitlines()[-1])
    assert row['outcome'] == 'miss' and row['ticket_state'] == 'one_miss' and abs(row['pnl'] + 0.3) < 1e-9

    # Void -> outcome void, pnl None
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: ledger_for({'A': None, 'B': 3, 'C': 3}, {'A': 'void'}))
    assert ou.settle('2026-12-22', tmp_path, tmp_path, ou.BUFFER) == 1
    row = json.loads(path.read_text().splitlines()[-1])
    assert row['outcome'] == 'void' and row['ticket_state'] == 'void' and row['pnl'] is None

    # Conflicting actuals stay pending
    path.write_text(''.join(json.dumps(r) + '\n' for r in decisions))
    conflicting = ledger_for({'A': 11, 'B': 3, 'C': 3}) + [
        {'row_type': 'settlement', 'target_date': '2026-12-22', 'game_tag': 'X_Y',
         'player': 'A', 'market': 'pts', 'line': 12, 'side': 'over',
         'actual': 10, 'outcome': 'miss', 'results_sha256': 'b' * 64}
    ]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: conflicting)
    assert ou.settle('2026-12-22', tmp_path, tmp_path, ou.BUFFER) == 0


def test_schedule_ou_sgm_isolation_and_order(monkeypatch, tmp_path):
    import inspect
    import nba_daily_schedule as schedule

    src = inspect.getsource(schedule.run_pregame)
    assert src.index('_ou_sgm_after_publish(') > src.index('_sgm_buffer_after_publish(')

    class Log:
        def __init__(self):
            self.calls = []

        def step(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    log = Log()
    deployed = []
    monkeypatch.setattr(schedule, '_deploy', lambda *a: deployed.append(a) or 'ok')
    responses = [subprocess.TimeoutExpired(['py'], 600), SimpleNamespace(stdout='recorded\n')]
    def fake_run(*a, **k):
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    monkeypatch.setattr(schedule.subprocess, 'run', fake_run)
    schedule._ou_sgm_after_publish('2026-12-22', tmp_path, tmp_path, log)
    assert log.calls[0][0] == ('ou_sgm_buffer_record', 'shadow_timeout')
    assert log.calls[1][0] == ('ou_sgm_value_record', 'ok')
    assert len(deployed) == 1

    # _ou_sgm_step isolates failure in one arm
    log2 = Log()
    seen = []

    def fake_settle(_day, _analysis, _ledger, arm):
        seen.append(arm)
        if arm == ou.BUFFER:
            raise RuntimeError('boom')
        return 2

    monkeypatch.setattr(ou, 'settle', fake_settle)
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    schedule._ou_sgm_step('2026-12-22', log2)
    assert seen == [ou.BUFFER, ou.VALUE]
    assert log2.calls[0][0] == ('ou_sgm_buffer_settle', 'failed')
    assert log2.calls[1][0] == ('ou_sgm_value_settle', 'ok')


def test_forward_evaluator_checkpoint_and_bootstrap(tmp_path):
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_ou_sgm/forward_eval.py'
    spec = importlib.util.spec_from_file_location('ou_sgm_eval_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = []
    for day, n in [('2026-12-22', 99), ('2026-12-23', 2), ('2026-12-24', 1)]:
        rows.append({'row_type': 'snapshot', 'day': day})
        for i in range(n):
            rows.append({'row_type': 'decision', 'day': day, 'ticket_id': str(i), 'status': 'selected'})
            if day != '2026-12-23' or i != 0:
                rows.append({'row_type': 'settlement', 'day': day, 'ticket_id': str(i), 'outcome': 'hit', 'pnl': 1.0})
    assert mod.status(rows={'OU_SGM_BUFFER': rows})['OU_SGM_BUFFER']['bets'] == 99
    rows.append({'row_type': 'settlement', 'day': '2026-12-23', 'ticket_id': '0', 'outcome': 'miss', 'pnl': -0.3})
    result = mod.evaluate(
        rows={'OU_SGM_BUFFER': rows},
        only='OU_SGM_BUFFER',
        out_dir=tmp_path,
        baseline=[{'day': '2026-12-22', 'live': [{'pnl': 0.0}]}],
    )['OU_SGM_BUFFER']
    assert result['progress']['bets'] == 101
    assert result['cutoff'] == '2026-12-23'
    assert result['baseline_bets'] == 1
    assert len(result['ci95']) == 2
