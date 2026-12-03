import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402


def _obs(day, mid, n=1):
    base = {'target_date': day, 'game_tag': 'A_B', 'player': 'P', 'market': 'PTS', 'line': 10, 'side': 'over',
            'row_type': 'model_obs', 'snapshot_role': 'production', 'post_tip': False, 'recorded_at': day + 'T00:00',
            'probability_model_id': mid, 'p_ms2_m2': 0.5, 'p_ms4': 0.6, 'first_game_out_pool': 30}
    return base


def test_rows_segment_by_full_model_id(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, '_verified_settlement', lambda r: True)
    current = ev.coefficient_version()
    assert current.startswith('nba_engine:ms2m3:')
    # 同一個 M3 sha、但 M2／MS2 係數唔同 = 另一個完整 ID：唔准撈埋
    sha = current.split(':')[2]
    other = f'nba_engine:ms2m3:{sha}:{"0" * 16}'
    lines = []
    for mid in (current, other):
        o = _obs('2026-12-05', mid)
        lines.append(o)
    lines[1]['player'] = 'Q'
    for o in list(lines):
        lines.append({'target_date': o['target_date'], 'game_tag': 'A_B', 'player': o['player'], 'market': 'PTS',
                      'line': 10, 'side': 'over', 'row_type': 'settlement', 'outcome': 'hit'})
    (tmp_path / '2026-12-05.jsonl').write_text('\n'.join(json.dumps(x) for x in lines))
    got = ev.rows(tmp_path, current)
    assert len(got) == 1 and got[0]['player_game'][2] == 'P'
    assert ev.rows(tmp_path, other)[0]['player_game'][2] == 'Q'


def test_frozen_result_path_binds_full_id(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, 'coefficient_version', lambda: 'nba_engine:ms2m3:aaaaaaaa:' + '1' * 16)
    ev.evaluate(tmp_path, out_dir=tmp_path)
    monkeypatch.setattr(ev, 'coefficient_version', lambda: 'nba_engine:ms2m3:aaaaaaaa:' + '2' * 16)
    first = ev.evaluate(tmp_path, out_dir=tmp_path)['M3F']
    assert first['status'] == 'not_ready'      # 唔會沿用另一個 ID 嘅結果


def test_first_observation_fallback_to_m2_drops_whole_leg(tmp_path, monkeypatch):
    """首筆 production 退 M2（冇 p_ms4），第二筆先有 M3：成腿唔計，唔准跳去第二筆。"""
    monkeypatch.setattr(ev, '_verified_settlement', lambda r: True)
    current = ev.coefficient_version()
    first = _obs('2026-12-05', current)
    first['p_ms4'] = None
    first['recorded_at'] = '2026-12-05T00:00'
    second = _obs('2026-12-05', current)
    second['recorded_at'] = '2026-12-05T01:00'
    settle = {'target_date': '2026-12-05', 'game_tag': 'A_B', 'player': 'P', 'market': 'PTS', 'line': 10,
              'side': 'over', 'row_type': 'settlement', 'outcome': 'hit'}
    (tmp_path / '2026-12-05.jsonl').write_text('\n'.join(json.dumps(x) for x in (second, first, settle)))
    assert ev.rows(tmp_path, current) == []
    # 首筆係別個完整 ID 都一樣：成腿唔計
    first['p_ms4'] = 0.6
    first['probability_model_id'] = 'nba_engine:ms2m2:x'
    (tmp_path / '2026-12-05.jsonl').write_text('\n'.join(json.dumps(x) for x in (second, first, settle)))
    assert ev.rows(tmp_path, current) == []
