"""EXP-20261202-03 tagging: arm definitions and no-future-leakage (synthetic ledger only)."""
import importlib.util
import json
from pathlib import Path

path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_featured_disagree/evaluate.py'
spec = importlib.util.spec_from_file_location('featured_disagree_eval', path)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

SHA = 'a' * 64


def _settle(day, player, tag, minutes, market='pts', actual=10, line=5.0):
    return {'row_type': 'settlement', 'target_date': day, 'game_tag': tag, 'player': player, 'market': market,
            'line': line, 'side': 'over', 'outcome': 'hit', 'actual': actual, 'y': 1, 'minutes': minutes,
            'results_sha256': SHA, 'settled_at': '2026-01-01T00:00:00+00:00'}


def _write(root, rows_by_day):
    for day, rows in rows_by_day.items():
        (root / f'{day}.jsonl').write_text('\n'.join(json.dumps({'target_date': day, 'tip_unknown': False, 'post_tip': False, 'late_write': False, **r}) for r in rows))


def _ledger(tmp_path, with_future=False):
    days = {}
    for i in range(1, 11):                       # ten history days, AAA_BBB plays every day
        d = f'2026-11-{i:02d}'
        days[d] = [_settle(d, 'Star', 'AAA_BBB', '30:00', 'reb', 9), _settle(d, 'Mate', 'AAA_BBB', '20:00')]
    day = '2026-12-03'
    days[day] = [
        {'row_type': 'model_obs', 'game_tag': 'AAA_BBB', 'player': 'Mate', 'team': 'AAA', 'market': 'pts', 'line': 6.0,
         'snapshot_role': 'production', 'p_s2': 0.30, 'price_at_model': 1.80, 'recorded_at': '2026-12-02T10:00:00+00:00'},
        {'row_type': 'model_obs', 'game_tag': 'AAA_BBB', 'player': 'Star', 'team': 'AAA', 'market': 'reb', 'line': 8.0,
         'snapshot_role': 'production', 'p_s2': 0.55, 'price_at_model': 1.80, 'recorded_at': '2026-12-02T10:00:00+00:00'},
        {'row_type': 'availability_obs', 'game_tag': 'AAA_BBB', 'player': 'Other', 'team': 'AAA', 'espn_status': 'Day-To-Day',
         'snapshot_role': 'production', 'snapshot_id': 's1', 'recorded_at': '2026-12-02T10:00:00+00:00'}]
    if with_future:
        for i in range(4, 8):
            d = f'2026-12-{i:02d}'
            days[d] = [_settle(d, 'Mate', 'AAA_BBB', '48:00'), _settle(d, 'Star', 'AAA_BBB', '0:00', 'reb', 0)]
            days[d].append({'row_type': 'availability_obs', 'game_tag': 'AAA_BBB', 'player': 'Star', 'team': 'AAA',
                            'espn_status': 'Out', 'snapshot_role': 'production', 'snapshot_id': 'f', 'recorded_at': '2026-12-04T00:00:00+00:00'})
    root = tmp_path / ('with' if with_future else 'without')
    root.mkdir()
    _write(root, days)
    return root


def _tags(root, player, team, market, line):
    data = ev.load_ledger(root)
    return ev.tag_leg(data, '2026-12-03', 'AAA_BBB', player, team, market, line)


def test_ds_threshold_and_unknown(tmp_path):
    root = _ledger(tmp_path)
    assert _tags(root, 'Mate', 'AAA', 'pts', 6)['DS'] is True       # |0.30 − 0.556| = 0.256
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['DS'] is False      # |0.55 − 0.556| < 0.15
    assert _tags(root, 'Star', 'AAA', 'reb', 9)['DS'] is None       # no production observation → unknown, never guessed


def test_h4_returning_core_is_self_and_teammate_flag(tmp_path):
    root = _ledger(tmp_path)
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] is False   # last team game (11-10) he played, so not returning
    # make him sit out the previous team game: add a later game day where Star has 0 minutes
    _write(root, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0), _settle('2026-12-01', 'Mate', 'AAA_BBB', '20:00')]})
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] is True    # returning star himself
    assert _tags(root, 'Mate', 'AAA', 'pts', 6)['AV_H4'] is True    # …and his teammate


def test_future_data_never_changes_earlier_tags(tmp_path):
    base, future = _ledger(tmp_path), _ledger(tmp_path, with_future=True)
    _write(base, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0)]})
    _write(future, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00', 'reb', 0)]})
    for who, market, line in (('Star', 'reb', 8), ('Mate', 'pts', 6)):
        assert _tags(base, who, 'AAA', market, line) == _tags(future, who, 'AAA', market, line)


def test_evaluate_freezes_and_holm_uses_only_frozen_arms(tmp_path):
    rows = [{'id': f'r{i}', 'day': f'2026-12-{i % 20 + 1:02d}', 'state': 'lost', 'pnl': -1.0,
             'tags': {'DS': True, 'AV_H1': False, 'AV_H3': None, 'AV_H4': False}} for i in range(150)]
    out = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='DS')
    assert out['DS']['n_bets'] == 150 and out['DS']['verdict'] == 'holm_pending'
    assert ev.evaluate(out_dir=tmp_path, rows=[], data={}, only='DS')['DS']['n_bets'] == 150   # frozen, not recomputed
    assert ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='AV_H1')['AV_H1']['status'] == 'not_ready'
    st = ev.status(rows=rows, sgm_days=[])
    assert st['DS']['ready'] and st['AV_H3']['unknown'] == 150 and st['AV_H1']['removed'] == 0


def test_unknown_tip_excluded_and_h4_teammate_not_leaked(tmp_path):
    root = _ledger(tmp_path)
    path = root / '2026-12-03.jsonl'
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    entries[1]['tip_unknown'] = True
    path.write_text('\n'.join(json.dumps(r) for r in entries))
    tags = _tags(root, 'Mate', 'AAA', 'pts', 6)
    assert tags['AV_H4'] is None
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['DS'] is None
    entries[2]['tip_unknown'] = True
    path.write_text('\n'.join(json.dumps(r) for r in entries))
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H3'] is None


def test_interim_uses_first_60_and_reports_stats(tmp_path):
    rows = [{'id': str(i), 'day': '2026-12-03', 'state': 'lost', 'pnl': -1,
             'stat': 'pts' if i < 30 else 'reb', 'tags': {a: True for a in ev.ARMS}} for i in range(80)]
    result = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='DS_I')['DS_I']
    assert result['n_bets'] == 60
    assert result['by_stat']['pts']['n_bets'] == 30
    assert result['by_stat']['reb']['n_bets'] == 30


def test_holm_is_independent_of_freezing_order(tmp_path):
    rows = [{'id': str(i), 'day': '2026-12-03', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    results = []
    for index, order in enumerate((ev.ARMS, tuple(reversed(ev.ARMS)))):
        out = tmp_path / str(index)
        for arm in order:
            ev.evaluate(out_dir=out, rows=rows, data={}, only=arm)
        final = ev.evaluate(out_dir=out, rows=rows, data={}, sgm_days=[])
        results.append({a: (final[a]['holm_p'], final[a]['verdict']) for a in ev.ARMS})
    assert results[0] == results[1]
    assert all(v[1] == 'recommend' for v in results[0].values())


def test_stopped_arms_never_freeze_and_ds_keeps_four_member_holm(tmp_path):
    """EXP-20261223-06：停咗嘅三臂夠數都唔凍結；DS 照用四臂 Holm，其餘當 p = 1。"""
    rows = [{'id': str(i), 'day': f'2026-12-{i % 20 + 1:02d}', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    out = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, sgm_days=[], stopped=ev.STOPPED)
    for arm in ev.STOPPED:
        assert out[arm] == out[arm + '_I'] == {'status': 'stopped'}
        assert not list(tmp_path.glob(f'*-{arm}*-result.json'))
    assert abs(out['DS']['holm_p'] - min(1, 4 * out['DS']['p_one_sided'])) < 1e-12


def test_old_frozen_file_of_a_stopped_arm_cannot_loosen_ds_holm(tmp_path):
    rows = [{'id': str(i), 'day': f'2026-12-{i % 20 + 1:02d}', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    for arm, p in (('DS', 0.014), ('AV_H1', 0.001)):
        ev._write(tmp_path / f'{ev.EXPERIMENT}-{arm}-result.json', {'p_one_sided': p, 'ci95': [-0.3, -0.1]})
    out = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, sgm_days=[], stopped=ev.STOPPED)
    assert abs(out['DS']['holm_p'] - 0.056) < 1e-12 and out['DS']['verdict'] == 'undecided'


def test_h4_no_six_game_minimum():
    data = {'minutes': {'Star': {'2026-11-01': [('2026-11-01T00:00:00+00:00', 30)], '2026-11-02': [('2026-11-02T00:00:00+00:00', 0)]}},
            'team_days': {'AAA': {'2026-11-02': ['2026-11-02T00:00:00+00:00']}}, 'avail': {}}
    assert ev._returning_core(data, 'Star', 'AAA', '2026-12-03', set(), '2026-12-03T00:00:00+00:00') is True


def test_export_timeout_terminates_worker(monkeypatch):
    import time
    monkeypatch.setattr(ev, '_export_worker', lambda repo, conn: time.sleep(5))
    import pytest
    with pytest.raises(TimeoutError):
        ev._export_with_timeout(Path('.'), timeout=0.05)


def test_late_or_missing_settlement_time_does_not_leak(tmp_path):
    root = _ledger(tmp_path)
    before = _tags(root, 'Star', 'AAA', 'reb', 8)
    rows = [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00')]
    rows[0]['settled_at'] = '2026-12-03T00:00:00+00:00'
    _write(root, {'2026-12-01': rows})
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H1'] == before['AV_H1']
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] == before['AV_H4']
    del rows[0]['settled_at']
    _write(root, {'2026-12-01': rows})
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] == before['AV_H4']


def test_force_refuses_frozen_results(tmp_path):
    import pytest
    rows = [{'id': str(i), 'day': '2026-12-03', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='DS')
    path = tmp_path / f'{ev.EXPERIMENT}-DS-result.json'
    original = path.read_bytes()
    with pytest.raises(ValueError, match='delete.*manually'):
        ev.evaluate(out_dir=tmp_path, rows=rows, data={}, only='DS', force=True)
    assert path.read_bytes() == original


def test_deadline_single_calls_never_judge(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    class Deadline(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 6, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(ev, 'datetime', Deadline)
    rows = [{'id': str(i), 'day': '2026-12-03', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    finals = []
    for index, order in enumerate((ev.ARMS, tuple(reversed(ev.ARMS)))):
        out = tmp_path / str(index)
        for arm in order:
            ev.evaluate(out_dir=out, rows=rows, data={}, only=arm)
            assert not (out / f'{ev.EXPERIMENT}-holm-result.json').exists()
        result = ev.evaluate(out_dir=out, rows=rows, data={}, sgm_days=[])
        finals.append({a: (result[a]['holm_p'], result[a]['verdict']) for a in ev.ARMS})
    assert finals[0] == finals[1]


def test_export_receive_timeout_after_partial_message(monkeypatch):
    import os
    import time
    import pytest
    def partial(repo, conn):
        os.write(conn.fileno(), b'\x00\x00\x10\x00x')
        time.sleep(5)
    monkeypatch.setattr(ev, '_export_worker', partial)
    with pytest.warns(RuntimeWarning), pytest.raises(TimeoutError, match='receive'):
        ev._export_with_timeout(Path('.'), timeout=0.1)


def test_export_join_timeout(monkeypatch):
    import time
    import pytest
    def hangs_after_send(repo, conn):
        conn.send((True, {}))
        time.sleep(5)
    monkeypatch.setattr(ev, '_export_worker', hangs_after_send)
    with pytest.warns(RuntimeWarning), pytest.raises(TimeoutError, match='join'):
        ev._export_with_timeout(Path('.'), timeout=0.1)


def test_late_settlement_cannot_replace_previous_team_game(tmp_path):
    root = _ledger(tmp_path)
    _write(root, {'2026-12-01': [_settle('2026-12-01', 'Star', 'AAA_BBB', '0:00')]})
    before = _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4']
    late = _settle('2026-12-02', 'Mate', 'AAA_BBB', '20:00')
    late['settled_at'] = '2026-12-03T00:00:00+00:00'
    _write(root, {'2026-12-02': [late]})
    assert before is True
    assert _tags(root, 'Star', 'AAA', 'reb', 8)['AV_H4'] is before


def test_deadline_retry_excludes_later_games_from_frozen_family(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    class July(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 7, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(ev, 'datetime', July)
    rows = [{'id': str(i), 'day': '2027-06-30', 'state': 'lost', 'pnl': -1,
             'tags': {'DS': True, 'AV_H1': i < 149, 'AV_H3': False, 'AV_H4': False}}
            for i in range(150)]
    rows.append({'id': 'late', 'day': '2027-07-01', 'state': 'won', 'pnl': 100,
                 'tags': {a: True for a in ev.ARMS}})
    result = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, sgm_days=[])
    family = json.loads((tmp_path / f'{ev.EXPERIMENT}-holm-result.json').read_text())
    assert result['DS']['n_bets'] == 150 and result['DS']['roi'] == -1
    assert result['AV_H1']['status'] == 'not_ready' and result['AV_H1']['bets'] == 149
    progress = ev.status(rows=rows, sgm_days=[])['AV_H1']
    assert progress['bets'] == 149 and not progress['ready']
    assert family['eligible'] == ['DS'] and family['adjusted']['AV_H1'] == 1
    assert not (tmp_path / f'{ev.EXPERIMENT}-AV_H1-result.json').exists()


def test_export_timeout_default_and_shared_records_cache(monkeypatch):
    import inspect
    assert inspect.signature(ev._export_with_timeout).parameters['timeout'].default == 900
    calls = []
    monkeypatch.setattr(ev, '_export_with_timeout', lambda repo: calls.append(repo) or {'status': 'valid', 'featured_records': []})
    ev._cache().clear()
    ev.featured_records()
    ev.featured_records()
    assert len(calls) == 1
    ev._cache().clear()


def test_one_arm_failure_does_not_block_other_arms(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "_final_rows", lambda rows: (_ for _ in ()).throw(ValueError("broken arm")))
    monkeypatch.setattr(ev, "_sgm_status", lambda *args: {"ready": False})
    results = ev.evaluate(out_dir=tmp_path, data=[], rows=[], sgm_days=[])
    assert "broken arm" in results[next(iter(ev.ARMS))]["error"]
    assert results["SGM_AV"]["status"] == "not_ready"


def test_sgm_error_does_not_skip_family_judgement(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, '_sgm_status', lambda *args: (_ for _ in ()).throw(RuntimeError('offline')))
    judged = []
    monkeypatch.setattr(ev, '_judge_family', lambda out, results, now, stopped=(): (judged.append(True) or results))
    result = ev.evaluate(out_dir=tmp_path, rows=[], sgm_days=[], data=[])
    assert result['SGM_AV']['status'] == 'error'
    assert judged == [True]


def test_deadline_arm_error_retries_before_freezing_family(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    class July(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 7, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(ev, 'datetime', July)
    rows = [{'id': str(i), 'day': '2027-06-30', 'state': 'lost', 'pnl': -1,
             'tags': {a: True for a in ev.ARMS}} for i in range(150)]
    original = ev._arm_result
    def flaky(rows, arm, *args):
        if arm == 'DS':
            raise RuntimeError('temporary')
        return original(rows, arm, *args)
    monkeypatch.setattr(ev, '_arm_result', flaky)
    result = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, sgm_days=[])
    assert result['DS']['status'] == 'error'
    assert not (tmp_path / f'{ev.EXPERIMENT}-holm-result.json').exists()
    monkeypatch.setattr(ev, '_arm_result', original)
    result = ev.evaluate(out_dir=tmp_path, rows=rows, data={}, sgm_days=[])
    assert 'DS' in json.loads((tmp_path / f'{ev.EXPERIMENT}-holm-result.json').read_text())['eligible']
    assert result['DS']['holm_p'] is not None
