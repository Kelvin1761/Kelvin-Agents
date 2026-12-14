import importlib.util
from pathlib import Path

path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_strategy/forward_eval.py'
spec = importlib.util.spec_from_file_location('strategy_forward_eval', path)
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_whole_day_cluster_bootstrap_and_missing_block(tmp_path):
    days = []
    for n in range(2):
        day = f'2026-12-{15+n}'
        a = [{'day': day, 'state': 'won', 'odds': 2.0} for _ in range(251)]
        b = [{'day': day, 'state': 'lost', 'odds': 2.0} for _ in range(3)]
        days.append(({'date': day, 'unknown_buffer': []}, {'arms': {'buffer_ge_0_5': a, 'ou_balanced': a, 'baseline': b}}))
    assert ev.status(days=days)['BUF500']['ready']
    result = ev.evaluate(out_dir=tmp_path, only='BUF500', days=days)['BUF500']
    assert result['n_bets'] == 502 and result['baseline_bets'] == 6
    assert result['ci95'] == [2, 2] and result['interim'] and not result['pass']
    assert ev.evaluate(out_dir=tmp_path, only='BUF500', days=[])['BUF500'] == result
    days[0][0]['unknown_buffer'] = [{}]
    assert ev.status(days=days)['BUF500']['blocked_reason'] == 'missing_buffer_projection'


def test_missing_day_and_partial_day_do_not_block_checkpoint(tmp_path):
    import hashlib
    import json

    folder = tmp_path / 'research' / 'featured_shadow'
    folder.mkdir(parents=True)
    for n in range(3):
        (tmp_path / f'2026-12-{15+n} NBA Analysis').mkdir()
    for n in (0, 2):
        day = f'2026-12-{15+n}'
        decision = {'date': day, 'missing': [{'game_tag': 'X_Y', 'reason': 'missing_partial_snapshot'}] if n == 0 else []}
        path = folder / f'{day}.json'
        path.write_text(json.dumps(decision))
        bets = [{'day': day, 'state': 'won', 'odds': 2.0} for _ in range(250)]
        (folder / f'{day}.results.json').write_text(json.dumps({
            'decision_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'arms': {'buffer_ge_0_5': bets, 'ou_balanced': bets, 'baseline': bets},
        }))
    state = ev.status(analysis=tmp_path)
    assert state['BUF500']['ready'] and state['BUF500']['missing_days'] == 2
    assert state['BAL500']['ready']
    result = ev.evaluate(analysis=tmp_path, out_dir=tmp_path / 'out', only='BUF500')['BUF500']
    assert result['n_bets'] == 500 and result['missing_days'] == 2
    assert result['missing_details'][1] == {'date': '2026-12-16', 'missing': [{'reason': 'missing_decision'}]}
    assert ev.status(analysis=tmp_path)['BUF2500']['blocked_reason'] is None
