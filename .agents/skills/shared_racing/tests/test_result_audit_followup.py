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
    (meeting / 'Race_1_Logic.json').write_text('{}')
    import hkjc_publication_receipt
    class Core:
        publication = hkjc_publication_receipt

        def select_prerace_snapshot(self, *_):
            return meeting, None, True
        def load_structured_results(self, *_, **kwargs):
            return {1: {'results': [{'horse_no': 1, 'horse_name': '後備', 'placing': 1}, {'horse_no': 2, 'horse_name': '乙', 'placing': 2}, {'horse_no': 3, 'horse_name': '丙', 'placing': 3}]}}
    monkeypatch.setattr(mp, '_hkjc_logic_rows', lambda *_, **__: {1: {'name': '甲', 'ability': 10, 'model_id': None}, 2: {'name': '乙', 'ability': 9, 'model_id': None}, 3: {'name': '丙', 'ability': 8, 'model_id': None}})
    from types import SimpleNamespace
    monkeypatch.setattr(mp, '_hkjc_verified', lambda *_: SimpleNamespace(complete=True, path=meeting / '全日賽果.json', raw=b'{}'))
    core_instance = Core()
    assert mp.collect_meeting('hkjc', meeting, core=core_instance)[0] == []
    original = core_instance.load_structured_results
    def matching(*args, **kwargs):
        result = original(*args, **kwargs)
        result[1]['results'][0]['horse_name'] = '甲'
        return result
    monkeypatch.setattr(core_instance, 'load_structured_results', matching)
    assert len(mp.collect_meeting('hkjc', meeting, core=core_instance)[0]) == 1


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


def test_followup_calibration_requires_complete_places():
    import model_probability as mp
    race = {'date': '2026-12-01', 'meeting': 'm', 'race': 1,
            'rows': [{'n': n, 'pos': p} for n, p in enumerate([1, 3, 3, 4, 5], 1)]}
    assert mp.eligible([race], 'hkjc') == []


def test_followup_reflector_rejects_changed_identity():
    picks = [{'horse_no': n, 'horse_name': name, 'derived_rank': n} for n, name in [(1, '甲'), (2, '乙'), (3, '丙'), (4, '丁')]]
    rows = [{'horse_no': n, 'horse_name': name, 'placing': p} for n, name, p in [(1, '後備', 1), (2, '乙', 1), (3, '丙', 3), (4, '丁', 4)]]
    assert core.build_race_performances('hkjc', {'races': [{'race_num': 1}]}, {1: {'results': rows}}, {1: picks}) == []


def test_followup_number_format_identity():
    from hkjc_result_position import validate_horse_identities
    with pytest.raises(ValueError):
        validate_horse_identities([{'horse_no': '01', 'horse_name': '後備'}], {'1': {'horse_name': '甲'}})


def test_followup_lone_dead_heat_marker_rejected():
    logic = {'horses': {str(n): {'horse_name': str(n), 'python_auto': {'ability_score_raw': 10-n, 'model_blend_delta': 0}} for n in range(1, 6)}}
    rows = [{'horse_no': n, 'horse_name': str(n), 'pos': p} for n, p in [(1, '1'), (2, '2'), (3, '3 平頭馬'), (4, '5'), (5, 'PU')]]
    with pytest.raises(ValueError, match='incomplete placing'):
        blend._race(logic, {'results': rows})


def test_followup_replay_keeps_joint_third():
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    from reflector_auto_stats import compute_race_stats
    results = [(1, 1, 'a'), (2, 2, 'b'), (3, 3, 'c'), (3, 5, 'e'), (5, 4, 'd')]
    picks = [(n, n, str(n)) for n in range(1, 5)]
    stats = compute_race_stats(picks, results, {})
    assert len(stats.actual_top3) == 4


def test_reflector_stats_keeps_dead_heat_rows_and_both_winners(tmp_path):
    import json
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    from reflector_auto_stats import compute_race_stats, parse_results_file
    rows = [{'horse_no': n, 'horse_name': str(n), 'pos': pos} for n, pos in [(1, '1 平頭馬'), (2, '1 平頭馬'), (3, '3 DH'), (4, '4'), (5, '退出')]]
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'1': {'results': rows}}))
    parsed = parse_results_file(str(path))[1]
    assert [(p, n) for p, n, _ in parsed] == [(1, 1), (1, 2), (3, 3), (4, 4)]      # 平頭馬唔再被丟，退出馬照舊唔入
    # 第 2 匹（平頭頭馬）係第一選：以前只認第一行，champion_hit 會 False
    picks = [(1, 2, '2'), (2, 4, '4'), (3, 5, '5')]
    stats = compute_race_stats(picks, parsed, {})
    assert stats.champion_hit and stats.top3_has_champ


def test_fallback_picks_must_match_result_identity():
    picks = [(1, 2, '原馬'), (2, 1, '甲'), (3, 3, '丙')]
    rows = [{'horse_no': n, 'horse_name': name, 'placing': p} for n, name, p in [(1, '甲', 1), (2, '後備', 1), (3, '丙', 3)]]
    assert core.build_race_performances('hkjc', {'races': [{'race_num': 1, 'top_picks': picks}]}, {1: {'results': rows}}, {}) == []


def test_legacy_dead_heat_positions():
    from eval_metrics import complete_top_three
    from hkjc_result_position import result_position
    for values in [('1DH', '1DH', '3'), ('1', '1', '3')]:
        rows = [{'horse_no': n, 'placing': result_position(p), 'pos_text': p} for n, p in enumerate(values, 1)]
        assert complete_top_three(rows)


def test_report_does_not_call_rejected_races_missing_results(tmp_path):
    report = core.render_markdown_report('hkjc', tmp_path, tmp_path / 'results.json', [], [], no_result_races=[1])
    assert '未有賽果、唔計入表現' not in report


def test_calibration_uses_one_result_version(tmp_path, monkeypatch):
    import json
    import model_probability as mp
    meeting = tmp_path / '2026-12-23_ShaTin'
    meeting.mkdir()
    path = meeting / '全日賽果.json'
    raw = {'1': {'results': [{'horse_no': n, 'horse_name': str(n), 'pos': str(n)} for n in range(1, 4)]}}
    path.write_text(json.dumps(raw))
    from types import SimpleNamespace
    monkeypatch.setattr(mp, '_hkjc_verified', lambda *_: SimpleNamespace(complete=True, path=path, raw=json.dumps(raw).encode()))
    (meeting / 'Race_1_Logic.json').write_text('{}')
    import hkjc_publication_receipt
    class Core:
        publication = hkjc_publication_receipt

        def select_prerace_snapshot(self, *_):
            return meeting, None, True
        def load_structured_results(self, platform, filename, data=None):
            assert data == raw
            filename.write_text('{}')  # 模擬核對期間賽果被更新
            return {1: {'results': [{'horse_no': n, 'horse_name': str(n), 'placing': n} for n in range(1, 4)]}}
    monkeypatch.setattr(mp, '_hkjc_logic_rows', lambda *_, **__: {n: {'name': str(n), 'ability': 10-n, 'model_id': None} for n in range(1, 4)})
    assert len(mp.collect_meeting('hkjc', meeting, core=Core())[0]) == 1
