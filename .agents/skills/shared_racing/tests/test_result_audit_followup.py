import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[4]
for path in ('shared_racing/race_reflector/scripts', 'shared_racing', 'shared_racing/scripts', 'hkjc_racing/hkjc_daily_auto'):
    sys.path.insert(0, str(ROOT / '.agents/skills' / path))
import unified_reflector_core as core
import hkjc_model_blend_forward as blend


def test_incomplete_placing_not_scored():
    picks = [{'horse_no': n, 'horse_name': str(n), 'derived_rank': n} for n in range(1, 5)]
    for positions in ([1, 2], [99, 99, 99]):
        rows = [{'horse_no': i, 'horse_name': str(i), 'placing': p} for i, p in enumerate(positions, 1)]
        assert core.build_race_performances('hkjc', {'races': [{'race_num': 1}]}, {1: {'results': rows}}, {1: picks}) == []


def test_blend_dead_heat_and_identity():
    logic = {'horses': {str(n): {'horse_name': name, 'python_auto': {'ability_score_raw': 10-n, 'model_blend_delta': 0}} for n, name in enumerate(['甲', '乙', '丙', '丁'], 1)}}
    rows = [{'horse_no': n, 'horse_name': name, 'pos': pos} for n, name, pos in [(1, '甲', '1 平頭馬'), (2, '乙', '1 平頭馬'), (3, '丙', '3'), (4, '丁', '4')]]
    assert blend._race(logic, {'results': rows})['metrics']['new']['champion']
    rows[0]['horse_name'] = '後備'
    with pytest.raises(ValueError):
        blend._race(logic, {'results': rows})


def test_probability_rejects_substitute(tmp_path, monkeypatch):
    import model_probability as mp
    meeting = tmp_path / '2026-12-23_ShaTin'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text('{}')
    class Core:
        def select_prerace_snapshot(self, *_):
            return meeting, None, True
        def load_structured_results(self, *_, **kwargs):
            return {1: {'results': [{'horse_no': 1, 'horse_name': '後備', 'placing': 1}, {'horse_no': 2, 'horse_name': '乙', 'placing': 2}]}}
    monkeypatch.setattr(mp, '_hkjc_logic_rows', lambda *_: {1: {'name': '甲', 'ability': 10, 'model_id': None}, 2: {'name': '乙', 'ability': 9, 'model_id': None}})
    assert mp.collect_meeting('hkjc', meeting, core=Core())[0] == []


def test_reflector_second_dead_heat_winner(tmp_path):
    import json
    picks = [{'horse_no': n, 'horse_name': str(n), 'derived_rank': i, 'composite_score': 10-i, 'grade': ''} for i, n in enumerate([2, 3, 4, 1], 1)]
    rows = [{'horse_no': n, 'horse_name': str(n), 'placing': p} for n, p in [(1, 1), (2, 1), (3, 3), (4, 4)]]
    races = core.build_race_performances('hkjc', {'races': [{'race_num': 1}]}, {1: {'results': rows}}, {1: picks})
    out = core.write_reflected_evaluation_summary(tmp_path, races, 'test')
    assert json.loads(out.read_text())['kpis']['champion'] == 1


def test_sealed_delta_accepts_chinese_dead_heat(tmp_path, monkeypatch):
    import json
    import hkjc_sealed_delta_forward as sealed
    import hkjc_forward_tracker as tracker
    from datetime import datetime, timezone
    meeting = tmp_path / '2026-12-23_ShaTin'
    logic = {'horses': {str(n): {'horse_name': str(n), 'python_auto': {'ability_score_raw': 10-n, 'delta': 0, 'flag': True}} for n in range(1, 5)}}
    results = {'1': {'results': [{'horse_no': n, 'horse_name': str(n), 'pos': p} for n, p in [(1, '1 平頭馬'), (2, '1 平頭馬'), (3, '3'), (4, '4')]]}}
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(tracker, '_meetings', lambda *_: [meeting])
    monkeypatch.setattr(tracker, '_results_races', lambda *_: results)
    monkeypatch.setattr(sealed, 'is_excluded', lambda *_: False)
    monkeypatch.setattr(sealed, '_candidates', lambda *_: {'1': [(now, now, json.dumps(logic).encode())]})
    rows, _, rejected = sealed.collect(tmp_path, '2026-12-23', 'delta', 'flag')
    assert not rejected and rows[0][0]['champion']


def test_incomplete_and_duplicate_placing_rejected_at_label():
    picks = [{'horse_no': n} for n in range(1, 5)]
    for pairs in ([(1, 1), (2, 2)], [(1, 1), (2, 2), (2, 2)], [(1, 1), (2, 3), (3, 3)]):
        rows = [{'horse_no': n, 'placing': p} for n, p in pairs]
        assert core.performance_label_from_rows(picks, rows) is None


def test_blend_missing_second_rejected():
    logic = {'horses': {str(n): {'horse_name': str(n), 'python_auto': {'ability_score_raw': 10-n, 'model_blend_delta': 0}} for n in range(1, 5)}}
    rows = [{'horse_no': n, 'horse_name': str(n), 'pos': p} for n, p in [(1, '1'), (2, '3 平頭馬'), (3, '3 平頭馬'), (4, '4')]]
    with pytest.raises(ValueError, match='incomplete placing'):
        blend._race(logic, {'results': rows})


def test_sealed_delta_rejects_reused_number_and_missing_second(tmp_path, monkeypatch):
    import json
    import hkjc_sealed_delta_forward as sealed
    import hkjc_forward_tracker as tracker
    from datetime import datetime, timezone
    meeting = tmp_path / '2026-12-23_ShaTin'
    logic = {'horses': {str(n): {'horse_name': str(n), 'python_auto': {'ability_score_raw': 10-n, 'delta': 0, 'flag': True}} for n in range(1, 5)}}
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(tracker, '_meetings', lambda *_: [meeting])
    monkeypatch.setattr(sealed, 'is_excluded', lambda *_: False)
    monkeypatch.setattr(sealed, '_candidates', lambda *_: {'1': [(now, now, json.dumps(logic).encode())]})
    for names, positions in [(['reserve', '2', '3', '4'], ['1', '2', '3', '4']),
                             (['1', '2', '3', '4'], ['1', '3 平頭馬', '3 平頭馬', '4'])]:
        results = {'1': {'results': [{'horse_no': n, 'horse_name': names[n-1], 'pos': positions[n-1]} for n in range(1, 5)]}}
        monkeypatch.setattr(tracker, '_results_races', lambda *_: results)
        rows, _, rejected = sealed.collect(tmp_path, '2026-12-23', 'delta', 'flag')
        assert not rows and rejected


def test_replay_label_extractors_keep_placings():
    au = [{'meeting': 'm', 'races_detail': [{'race_num': 1, 'top_picks': [(1, 1), (2, 2), (3, 3), (4, 4)], 'actual_top3': [(1, 1), (2, 2), (3, 3)]}]}]
    hk = [{'meeting': 'm', 'race': 1, 'models': {'x': {'picks': [1, 2, 3, 4]}}, 'actual_pos': {1: 1, 2: 2, 3: 3}}]
    assert core.extract_au_race_labels(au)['m / R1'] == 'Gold'
    assert core.extract_hkjc_race_labels(hk, 'x')['m / R1'] == 'Gold'
