import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
spec = importlib.util.spec_from_file_location('nba_3pm_bb_eval', ROOT / 'docs/experiments/patches/nba_3pm_bb/evaluate.py')
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def write_ledger(tmp_path, rows):
    (tmp_path / '2026-12-12.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))


def model(player, side='over', **extra):
    return {'row_type': 'model_obs', 'target_date': '2026-12-12', 'game_tag': 'A_B', 'player': player,
            'market': 'fg3m', 'line': 2.5, 'side': side, 'snapshot_role': 'production', 'post_tip': False,
            'recorded_at': '2026-12-12T01:00:00Z', 'p_final': .6 if side == 'over' else .4,
            'p_3pm_bb': .7 if side == 'over' else .3, **extra}


def settlement(player, side='over', **extra):
    return {'row_type': 'settlement', 'target_date': '2026-12-12', 'game_tag': 'A_B', 'player': player,
            'market': 'fg3m', 'line': 2.5, 'side': side, 'outcome': 'hit', 'y': 1, **extra}


def test_pairs_deduplicate_reverse_and_exclude(tmp_path):
    rows = [model('A'), model('A', 'under'), settlement('A'), settlement('A', 'under', outcome='miss', y=0),
            model('B', 'under'), settlement('B', 'under'), model('C'), settlement('C', outcome='void', y=None),
            model('D', p_3pm_bb=None), settlement('D'), model('E', post_tip=True), settlement('E')]
    write_ledger(tmp_path, rows)
    result = ev.load(tmp_path)
    assert len(result) == 2
    assert result[0]['day'] == '2026-12-11'
    assert result[0]['y'] == 1 and result[1]['y'] == 0
    assert abs(result[1]['p_3pm_bb'] - .7) < 1e-9
    assert ev.status(tmp_path)[ev.TEST]['bets'] == 2
    assert ev.evaluate(tmp_path, out_dir=tmp_path / 'reports')[ev.TEST]['status'] == 'not_ready'
    assert not (tmp_path / 'reports').exists()


def test_threshold_frozen_result_and_board(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, 'TARGET', 2)
    write_ledger(tmp_path, [model('A'), settlement('A'), model('B'), settlement('B')])
    result = ev.evaluate(tmp_path, out_dir=tmp_path / 'reports', only=ev.TEST)[ev.TEST]
    assert result['verdict'] == '建議上線' and result['ci95'][1] < 0
    assert result['n_legs'] == 2 and sum(x['n'] for x in result['calibration']) == 2
    write_ledger(tmp_path, [])
    assert ev.evaluate(tmp_path, out_dir=tmp_path / 'reports')[ev.TEST] == result
    assert ev.evaluate(tmp_path, out_dir=tmp_path, only='other') == {}


def test_line_prefilter_keeps_exclusions_and_still_rejects_truncated_rows(tmp_path):
    import pytest
    path = tmp_path / '2026-12-12.jsonl'
    path.write_text('\n'.join([json.dumps({'row_type': 'price_obs', 'market': 'pts'}), '',
                               json.dumps({'row_type': 'no_prediction', 'target_date': '2026-12-12', 'game_tag': None})]) + '\n')
    assert ev.load(tmp_path) == []
    good = path.read_text()
    for cut in ('{"row_type": "settlement", "mark', '{"row_type": "model_obs", "extra": {"a": 1}'):
        path.write_text(good + cut)
        with pytest.raises(ValueError):
            ev.load(tmp_path)


def test_skipped_lines_never_hide_truncation():
    for row in ('{"a":"x}","b":{"c":1}}', '{"a":"x{}","b":[{"c":"}"},{"d":"}}"}]}'):
        json.loads(row)
        assert ev._looks_complete(row)
        assert not any(ev._looks_complete(row[:cut]) for cut in range(len(row)))
    assert not ev._looks_complete('{"a":"q\\"}","b":1}')      # 有反斜線就唔估，照解讀


def test_balanced_but_corrupt_rows_are_not_silently_skipped(tmp_path):
    """引號、括號都夾得返但內容壞咗（跌咗引號、多咗逗號、斷電留低 NUL），以前會當「其他市場」靜靜跳過。"""
    import pytest
    path = tmp_path / '2026-12-12.jsonl'
    good = json.dumps(settlement('A'))
    path.write_text(json.dumps(model('A')) + '\n' + good + '\n')
    assert len(ev.load(tmp_path)) == 1
    for bad in (good.replace('"fg3m"', 'fg3m'), '{"market": "pts",}', '{"market": "pts" "line": 2}',
                '[{"market": "pts"}, {}', '{"market": "pts"}\x00', '\x00\x00{"market": "pts"}',
                '\x00\x00'):
        path.write_text(json.dumps(model('A')) + '\n' + bad + '\n')
        with pytest.raises(ValueError):
            ev.load(tmp_path)
    # Python 寫得出嘅非標準數字（NaN）唔可以變咗新錯誤
    path.write_text(json.dumps(model('A')) + '\n' + good + '\n' + json.dumps({'market': 'pts', 'p': float('nan')}) + '\n')
    assert len(ev.load(tmp_path)) == 1


def test_sharing_the_json_checker_across_threads_is_an_error():
    """連線冇加鎖，計劃係單線程用；第日有人多線程叫佢要即刻出聲。"""
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    import pytest
    with ThreadPoolExecutor(1) as pool, pytest.raises(sqlite3.ProgrammingError):
        pool.submit(ev._looks_complete, '{"market": "pts"}').result()
