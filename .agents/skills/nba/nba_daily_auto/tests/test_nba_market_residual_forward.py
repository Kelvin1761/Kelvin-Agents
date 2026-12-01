import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_market_residual/evaluate.py'
spec = importlib.util.spec_from_file_location('market_residual_eval', PATH)
eval_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_mod)


def make_rows(market, residual, days=30):
    y = int(residual >= 0)
    p = y - residual
    return [{'d': f'2026-12-{day:02}', 'player': f'P{n}', 'line': 5.5,
             'market': market, 'side': 'over' if n % 2 else 'under',
             'p': p if n % 2 else 1 - p, 'y': y if n % 2 else 1 - y}
            for day in range(1, days + 1) for n in range(100)]


@pytest.mark.parametrize('test,market,residual,expected', [
    ('AST', 'ast', .1, 'supported'), ('AST', 'ast', 0, 'rejected'), ('AST', 'ast', .01, 'undecided'),
    ('FG3', 'fg3m', -.1, 'supported'), ('FG3', 'fg3m', 0, 'rejected'), ('FG3', 'fg3m', -.01, 'undecided'),
])
def test_judgments_and_locked_result(tmp_path, test, market, residual, expected):
    rows = make_rows(market, residual)
    result = eval_mod.evaluate(out_dir=tmp_path, only=test, rows=rows)[test]
    assert result['verdict'] == expected
    assert eval_mod.evaluate(out_dir=tmp_path, only=test, rows=[])[test] == result
    assert result['sides']['over']['n'] == 1500


@pytest.mark.parametrize('test,market', [('AST', 'ast'), ('FG3', 'fg3m')])
def test_blind_before_ready(tmp_path, test, market):
    rows = make_rows(market, .1, days=29)
    result = eval_mod.evaluate(out_dir=tmp_path, only=test, rows=rows)[test]
    assert result['status'] == 'not_ready'
    assert 'primary_delta' not in result and 'ci95' not in result and 'sides' not in result
    assert not list(tmp_path.iterdir())


def test_reads_both_sides_and_excludes_post_tip(tmp_path):
    import json
    base = {'target_date': '2026-12-01', 'game_tag': 'BOS-LAL', 'player': 'P',
            'market': 'ast', 'line': 5.5}
    records = []
    for side in ('over', 'under'):
        leg = {**base, 'side': side}
        records.extend([
            {**leg, 'row_type': 'model_obs', 'snapshot_role': 'production', 'snapshot_id': 'a',
             'snapshot_created_at': '2026-11-30T10:00:00Z', 'p_final': .4},
            {**leg, 'row_type': 'model_obs', 'snapshot_role': 'final_refresh', 'snapshot_id': 'b',
             'snapshot_created_at': '2026-11-30T11:00:00Z', 'p_final': .9, 'post_tip': True},
            {**leg, 'row_type': 'settlement', 'outcome': 'win', 'y': 1},
        ])
    records.extend([
        {**base, 'line': 6, 'side': 'over', 'row_type': 'model_obs', 'snapshot_role': 'production',
         'snapshot_id': 'a', 'snapshot_created_at': '2026-11-30T10:00:00Z', 'p_final': .4},
        {**base, 'line': 6, 'side': 'over', 'row_type': 'settlement', 'outcome': 'hit', 'y': 1},
    ])
    (tmp_path / '2026-12-01.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in records))
    rows = eval_mod.legs(tmp_path)
    assert {r['side'] for r in rows} == {'over', 'under'}
    assert len(rows) == 2
    assert all(r['p'] == .4 for r in rows)


def test_interrupted_write_leaves_no_result_and_retry_succeeds(tmp_path, monkeypatch):
    real_dump = eval_mod.json.dump
    def interrupted(result, f, **kwargs):
        f.write('{"partial":')
        raise OSError('interrupted')
    monkeypatch.setattr(eval_mod.json, 'dump', interrupted)
    with pytest.raises(OSError):
        eval_mod.evaluate(out_dir=tmp_path, only='AST', rows=make_rows('ast', .1))
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(eval_mod.json, 'dump', real_dump)
    assert eval_mod.evaluate(out_dir=tmp_path, only='AST', rows=make_rows('ast', .1))['AST']['status'] == 'decided'


def test_competing_first_result_wins(tmp_path, monkeypatch):
    import json
    winner = {'status': 'decided', 'verdict': 'first'}
    real_link = eval_mod.os.link
    def race(source, destination):
        destination.write_text(json.dumps(winner))
        real_link(source, destination)
    monkeypatch.setattr(eval_mod.os, 'link', race)
    assert eval_mod.evaluate(out_dir=tmp_path, only='AST', rows=make_rows('ast', .1))['AST'] == winner
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize('test,market,y,p,delta', [
    ('AST', 'ast', 1, .4, .6), ('FG3', 'fg3m', 0, .8, -.8),
])
def test_paired_sides_use_over_and_count_unique_lines(tmp_path, test, market, y, p, delta):
    rows = []
    for day in range(1, 31):
        for n in range(100):
            base = {'d': f'2026-12-{day:02}', 'player': f'P{n}', 'market': market, 'line': 5.5}
            rows.extend([{**base, 'side': 'under', 'p': 1 - p, 'y': 1 - y},
                         {**base, 'side': 'over', 'p': p, 'y': y}])
    assert not eval_mod.status(rows=rows[:-2])[test]['ready']
    result = eval_mod.evaluate(out_dir=tmp_path, only=test, rows=rows)[test]
    assert result['verdict'] == 'supported'
    assert result['n_legs'] == 3000
    assert result['primary_delta'] == pytest.approx(delta)
    assert result['ci95'] == pytest.approx([delta, delta])
    assert result['sides']['over']['n'] == result['sides']['under']['n'] == 3000


def test_under_only_converted_and_over_preferred():
    base = {'d': '2026-12-01', 'player': 'P', 'market': 'ast', 'line': 5.5}
    under = {**base, 'side': 'under', 'y': 0, 'p': .7}
    over = {**base, 'side': 'over', 'y': 1, 'p': .4}
    converted = eval_mod._primary_rows([under])[0]
    assert converted['y'] == 1 and converted['p'] == pytest.approx(.3)
    assert eval_mod._primary_rows([under, over]) == [over]
    assert eval_mod._primary_rows([over, under]) == [over]
