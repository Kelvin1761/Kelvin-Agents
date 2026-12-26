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
    assert result['n_bets'] == 150 and result['verdict'] == 'recommend_rollback'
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


def test_missing_entire_date_blocks_later_days(tmp_path, monkeypatch):
    monkeypatch.setattr(forward, "_rest_day", lambda *args: False)
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 100)
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['bets'] == 75 and not state['ready']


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


def test_rest_day_archive_skips_gap_and_unconfirmed_blocks(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    write_day(tmp_path, '2026-12-22', 75)
    write_day(tmp_path, '2026-12-24', 75)
    monkeypatch.setattr(forward, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz: __import__('datetime').datetime(2027, 1, 1, tzinfo=tz))}))
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (set(), False)))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert not state['ready'] and state['missing']['date'] == '2026-12-23'
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (set(), True)))
    assert forward.status(analysis=tmp_path)[forward.TEST]['ready']
    monkeypatch.setitem(sys.modules, 'nba_schedule', SimpleNamespace(load_espn_schedule=lambda day: (_ for _ in ()).throw(AssertionError())))
    assert forward.status(analysis=tmp_path)[forward.TEST]['ready']


def test_excluded_frozen_game_currently_blocks_v2_evaluation(tmp_path):
    write_day(tmp_path, '2026-12-22', 2)
    path = tmp_path / 'research/featured_shadow/2026-12-22.results.json'
    data = json.loads(path.read_text())
    for rows in data['arms'].values():
        rows[:] = [row for row in rows if row['game_tag'] != 'G0']
    path.write_text(json.dumps(data))
    state = forward.status(analysis=tmp_path)[forward.TEST]
    assert state['missing']['reason'] == 'missing_or_mismatched_settlement'
