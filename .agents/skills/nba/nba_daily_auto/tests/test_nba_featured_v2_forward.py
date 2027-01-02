import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_featured_v2/forward_eval.py'
spec = importlib.util.spec_from_file_location('featured_v2_forward', SCRIPT)
forward = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forward)


def write_day(root, day, n, v2_profit=-1, v1_profit=1):
    base = root / 'research/featured_shadow'
    base.mkdir(parents=True, exist_ok=True)
    decision = base / f'{day}.json'
    picks = [{'game_tag': f'G{i}', 'player': f'P{i}', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 2.0} for i in range(n)]
    decision.write_text(json.dumps({'baseline': picks, 'arms': {'v1_shadow': picks}, 'missing': []}))
    rows = lambda profit: [{'game_tag': p['game_tag'], 'odds': p['price'], 'legs': [p], 'state': 'won' if profit > 0 else 'lost', 'profit': profit} for p in picks]
    data = {'decision_sha256': hashlib.sha256(decision.read_bytes()).hexdigest(),
            'arms': {'baseline': rows(v2_profit), 'v1_shadow': rows(v1_profit)}}
    (base / f'{day}.results.json').write_text(json.dumps(data))


def test_checkpoint_bootstrap_and_freeze(tmp_path):
    write_day(tmp_path, '2026-12-22', 75)
    assert not forward.status(analysis=tmp_path)[forward.TEST]['ready']
    write_day(tmp_path, '2026-12-23', 75)
    assert forward.status(analysis=tmp_path)[forward.TEST]['ready']
    result = forward.evaluate(analysis=tmp_path, out_dir=tmp_path, only=forward.TEST)[forward.TEST]
    assert result['n_bets'] == 150 and result['verdict'] == '未分到，維持現狀'
    assert '未有歷史重跑' in result['rollback_decision']['note']
    assert result['ci95'] == [-2, -2]
    write_day(tmp_path, '2026-12-24', 50, 1, -1)
    assert forward.evaluate(analysis=tmp_path, out_dir=tmp_path, only=forward.TEST)[forward.TEST] == result


def test_invalid_hash_fails_closed(tmp_path):
    write_day(tmp_path, '2026-12-22', 150)
    (tmp_path / 'research/featured_shadow/2026-12-22.json').write_text('{"changed": true}')
    with pytest.raises(ValueError, match='hash mismatch'):
        forward.status(analysis=tmp_path)


@pytest.mark.parametrize("missing", ["result", "pending", "decision"])
def test_incomplete_day_blocks_later_results(tmp_path, missing):
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-23', 1)
    write_day(tmp_path, '2026-12-24', 100)
    base = tmp_path / 'research/featured_shadow'
    if missing == 'result':
        (base / '2026-12-23.results.json').unlink()
    elif missing == 'decision':
        (base / '2026-12-23.json').unlink()
    else:
        path = base / '2026-12-23.results.json'
        data = json.loads(path.read_text())
        data['arms']['baseline'][0]['state'] = 'pending'
        path.write_text(json.dumps(data))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 75 and not state['ready']
    assert forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST]['status'] == 'not_ready'


def _fixed_today(monkeypatch, year, month, day):
    from datetime import datetime as real
    monkeypatch.setattr(forward, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz: real(year, month, day, tzinfo=tz))}))


def test_d41_past_day_without_decision_is_skipped_and_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_rest_day", lambda *args: False)
    _fixed_today(monkeypatch, 2027, 1, 2)
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 75)
    (tmp_path / '2026-12-26 NBA Analysis').mkdir()
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 150 and state['ready'] and state['missing'] is None
    assert state['skipped_days'] == ['2026-12-23', '2026-12-25', '2026-12-26']
    result = forward.evaluate(analysis=tmp_path, out_dir=tmp_path)[forward.TEST]
    # 結果檔只列到判決日為止
    assert result['skipped_days'] == ['2026-12-23'] and result['skipped_days_source'] == 'D41'
    assert result['n_bets'] == 150 and result['days'] == 2


def test_today_without_decision_still_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_rest_day", lambda *args: False)
    _fixed_today(monkeypatch, 2026, 12, 23)
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 75)
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 75 and state['skipped_days'] == [] and state['missing']['date'] == '2026-12-23'


@pytest.mark.parametrize('with_result', [True, False])
@pytest.mark.parametrize('broken', ['missing', 'baseline', 'v1_shadow'])
def test_d41_incomplete_decision_skips_whole_day(tmp_path, broken, with_result):
    for day, n in (('2026-12-22', 75), ('2026-12-23', 5), ('2026-12-24', 75)):
        write_day(tmp_path, day, n)
    base = tmp_path / 'research/featured_shadow'
    decision, path = base / '2026-12-23.json', base / '2026-12-23.results.json'
    d = json.loads(decision.read_text())
    if broken == 'missing':
        d['missing'] = [{'game_tag': 'MIL_ORL', 'reason': 'missing_partial_snapshot'}]
    elif broken == 'baseline':
        d['baseline'] = None
    else:
        d['arms'] = {}
    decision.write_text(json.dumps(d))
    if with_result:
        r = json.loads(path.read_text())
        with pytest.raises(ValueError, match='hash mismatch'):   # 跳過唔可以遮住雜湊錯
            forward.status(analysis=tmp_path)
        r['decision_sha256'] = hashlib.sha256(decision.read_bytes()).hexdigest()
        path.write_text(json.dumps(r))
    else:
        path.unlink()
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 150 and state['days'] == 2 and state['skipped_days'] == ['2026-12-23'] and state['missing'] is None


@pytest.mark.parametrize('with_result', [True, False])
@pytest.mark.parametrize('day', ['2026-12-23', '2026-12-24'])
def test_partial_decision_today_or_later_is_not_a_missing_day(tmp_path, monkeypatch, day, with_result):
    """21:00 出咗部分決定檔、開波前仲可以補跑：只可以等，唔准報缺日。"""
    _fixed_today(monkeypatch, 2026, 12, 23)
    monkeypatch.setattr(forward, "_rest_day", lambda *args: True)
    write_day(tmp_path, '2026-12-22', 5)
    write_day(tmp_path, day, 5)
    base = tmp_path / 'research/featured_shadow'
    decision, path = base / f'{day}.json', base / f'{day}.results.json'
    d = json.loads(decision.read_text())
    d['missing'] = [{'game_tag': 'MIL_ORL', 'reason': 'missing_partial_snapshot'}]
    decision.write_text(json.dumps(d))
    if with_result:
        r = json.loads(path.read_text())
        r['decision_sha256'] = hashlib.sha256(decision.read_bytes()).hexdigest()
        path.write_text(json.dumps(r))
    else:
        path.unlink()
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 5 and state['skipped_days'] == [] and state['missing']['date'] == day


def test_result_without_settlement_arms_blocks(tmp_path):
    write_day(tmp_path, '2026-12-22', 5)
    path = tmp_path / 'research/featured_shadow/2026-12-22.results.json'
    r = json.loads(path.read_text())
    del r['arms']['v1_shadow']
    path.write_text(json.dumps(r))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 0 and state['skipped_days'] == [] and state['missing']['reason'] == 'missing_settlement_arms'


def test_missing_shadow_settlement_blocks_checkpoint(tmp_path):
    write_day(tmp_path, '2026-12-22', 150)
    path = tmp_path / 'research/featured_shadow/2026-12-22.results.json'
    data = json.loads(path.read_text())
    data['arms']['v1_shadow'].pop()
    path.write_text(json.dumps(data))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert not state['ready'] and state['bets'] == 0
    assert state['missing']['date'] == '2026-12-22'
    assert state['missing']['reason'] == 'missing_or_mismatched_settlement'
    assert state['missing']['arm'] == 'v1_shadow'
    assert state['missing']['missing_picks'][0][:2] == ['G149', 'P149']


def test_v1_game_missing_blocks_even_with_matching_settlements(tmp_path):
    write_day(tmp_path, '2026-12-22', 1)
    base = tmp_path / 'research/featured_shadow'
    decision, result = base / '2026-12-22.json', base / '2026-12-22.results.json'
    d, r = json.loads(decision.read_text()), json.loads(result.read_text())
    d['arms']['v1_shadow'] = []
    r['arms']['v1_shadow'] = []
    decision.write_text(json.dumps(d))
    r['decision_sha256'] = hashlib.sha256(decision.read_bytes()).hexdigest()
    result.write_text(json.dumps(r))
    assert forward.status(analysis=tmp_path)[forward.TEST]['missing']['reason'] == 'missing_v1_game'
    d['v1_no_pick_games'] = ['G0']
    decision.write_text(json.dumps(d))
    r['decision_sha256'] = hashlib.sha256(decision.read_bytes()).hexdigest()
    result.write_text(json.dumps(r))
    # v2 係 v1 子集：v1 冇出注而 v2 有注係矛盾紀錄，唔准用 v1_no_pick_games 豁免
    assert forward.status(analysis=tmp_path)[forward.TEST]['missing']['reason'] == 'missing_v1_game'


def test_rest_day_archive_is_not_listed_as_missing(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 75)
    monkeypatch.setattr(forward, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz: __import__('datetime').datetime(2027, 1, 1, tzinfo=tz))}))
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (set(), False)))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['ready'] and state['skipped_days'] == ['2026-12-23']   # 查唔到賽程都係冇決定檔，照列明（D41）
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (set(), True)))
    assert forward.status(analysis=tmp_path)[forward.TEST]['skipped_days'] == []   # 證實冇波打＝休息日，唔算缺日
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (_ for _ in ()).throw(AssertionError())))
    assert forward.status(analysis=tmp_path)[forward.TEST]['ready']
