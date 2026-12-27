"""Real production scoring parity; synthetic inputs are not PIT acceptance."""
from __future__ import annotations

from copy import deepcopy
from contextlib import ExitStack
import hashlib
import json
from unittest.mock import patch

import pytest

from test_auto_outputs import _logic, auto_orchestrator as auto


def fixture(tmp_path):
    path = tmp_path / 'Race_1_Logic.json'
    logic = _logic()
    for number in range(3, 9):
        horse = deepcopy(logic['horses']['1'])
        horse['horse_name'] = f'合成測試{number}'
        horse['barrier'] = str(number)
        horse['_data']['raw_l400'] = str(23.0 + number / 10)
        horse['last_6_finishes'] = f'{number}-4-3-2-5-6'
        logic['horses'][str(number)] = horse
    path.write_text(json.dumps(logic, ensure_ascii=False), encoding='utf-8')
    return path, logic


def model_fingerprint(value):
    keys = ('ability_score_raw', 'ability_score', 'official_ranking_score', 'grade',
            'matrix_scores', 'feature_scores', 'overlays')
    payload = {n: {key: h['python_auto'].get(key) for key in keys}
               for n, h in value['horses'].items()}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode()).hexdigest()


@pytest.mark.parametrize('extra', ['2023-12-26', '2023-12-27', 'bad date', '99/99/9999'])
def test_profile_future_only_preserves_fallback_full_scoring(tmp_path, extra):
    path, logic = fixture(tmp_path)
    horse = logic['horses']['1']
    horse['hkjc_horse_id'] = 'HK_2023_J001'
    horse['_data']['hk_history'] = [{'date': '2023-12-01', 'distance': 1200, 'surface': '谷草'}]
    horse['_data'].pop('prev_distance', None)
    runner = auto.HKJCAutoOrchestrator(path)
    results = []
    for entries in ([], [{'date': extra, 'distance': 2000, 'venue_track': '沙田'}]):
        with patch.object(auto, '_get_profile_scraper', return_value=lambda _: {'entries': entries}):
            results.append(runner.score_logic_data(path, logic))
    assert results[0]['horses']['1']['_data']['prev_distance'] == 1200
    assert model_fingerprint(results[0]) == model_fingerprint(results[1])
    assert results[0]['python_auto_verdict'] == results[1]['python_auto_verdict']


def test_complete_scoring_api_preserves_inputs_and_production_result(tmp_path):
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    original = path.read_bytes()
    assert hashlib.sha256(json.dumps(logic, ensure_ascii=False).encode()).hexdigest() == \
        '4cad426625b23dfb0533909ca250d11f2d9b8eb1ca1d311fbe9b6f2d5d1a028b'
    with patch.object(auto, '_get_profile_scraper', return_value=None):
        before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
        result = runner.score_logic_data(path, logic)
        assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before
        assert path.read_bytes() == original
        assert logic == json.loads(original)
        assert result is not logic
        expected = runner.score_race(path)
    assert result == expected
    # 無截點證明嘅 Logic 賽績線唔入分；固定指紋涵蓋此缺失處理。
    assert all('formline_strength' not in h.get('_data', {}) for h in result['horses'].values())
    assert model_fingerprint(result) == '3d125c37f136e79a3d99cc910a97c4f3d3eab07430403f00b47e500ee29bce9a'
    events = [json.loads(line) for line in runner.log_path.read_text().splitlines()]
    assert [e['horse_number'] for e in events if e['event_type'] == 'horse_scored'] == list(logic['horses'])


def test_output_writer_uses_the_complete_shared_scoring_entry(tmp_path):
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    with patch.object(runner, 'score_logic_data', return_value=None) as score:
        with patch.object(auto, 'prepare_race_outputs') as prepare:
            assert runner.score_race(path) is None
            score.assert_called_once()
            assert score.call_args.args == (path, logic)
            assert score.call_args.kwargs['event_sink'] == runner._emit_event
            prepare.assert_not_called()


def test_invalid_logic_does_not_publish_outputs_or_events(tmp_path):
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    with patch.object(auto, '_get_profile_scraper', return_value=None), \
            patch.object(auto, 'validate_logic_data', return_value=['fixture invalid']):
        assert runner.score_logic_data(path, logic) is None
    assert {p.name for p in tmp_path.iterdir()} == {path.name}


def test_scoring_error_does_not_write_partial_outputs(tmp_path):
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    before = path.read_bytes()
    with patch.object(auto, '_get_profile_scraper', return_value=None), \
            patch.object(auto.RacingEngine, 'analyze_horse', side_effect=RuntimeError('fixture')):
        with pytest.raises(RuntimeError, match='fixture'):
            runner.score_logic_data(path, logic)
    assert path.read_bytes() == before
    assert {p.name for p in tmp_path.iterdir()} == {path.name}


def test_shared_entry_keeps_all_field_adjustments_and_final_verdict_order(tmp_path):
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    steps = []
    def record(name, function):
        def call(*args, **kwargs):
            steps.append(name)
            return function(*args, **kwargs)
        return call
    with ExitStack() as stack:
        stack.enter_context(patch.object(auto, '_get_profile_scraper', return_value=None))
        for owner, name in ((auto, '_apply_sip_enhancements'),
                            (runner, '_apply_mainline_shape_robustness'),
                            (runner, '_apply_overlays'),
                            (auto, '_refresh_grade_transparency'),
                            (runner, '_apply_7d_official_ranking'),
                            (auto, 'ensure_verdict'),
                            (runner, '_finalize_shadow_profiles'),
                            (auto.race_summary, 'attach')):
            stack.enter_context(patch.object(owner, name, side_effect=record(name, getattr(owner, name))))
        assert runner.score_logic_data(path, logic)
    assert steps == ['_apply_sip_enhancements', '_apply_mainline_shape_robustness',
                     '_apply_overlays', '_refresh_grade_transparency', '_apply_7d_official_ranking',
                     'ensure_verdict', '_finalize_shadow_profiles', 'attach']


def test_foreign_failure_restores_snapshot_and_skips_build(tmp_path):
    from hkjc_racing_engine import foreign_shadow, foreign_scored
    path, logic = fixture(tmp_path)
    runner = auto.HKJCAutoOrchestrator(path)
    def partial(horses, *args, **kwargs):
        horses['1']['foreign_assessment'] = {'score': 99}
        horses['1']['python_auto']['ability_score_raw'] = 1
        raise RuntimeError('partial')
    with patch.object(auto, '_get_profile_scraper', return_value=None), \
            patch.object(foreign_shadow, 'apply', return_value=None), \
            patch.object(foreign_scored, 'FOREIGN_SCORE_LIVE', False):
        baseline = runner.score_logic_data(path, logic)
    with patch.object(auto, '_get_profile_scraper', return_value=None), \
            patch.object(foreign_shadow, 'apply', side_effect=partial), \
            patch.object(foreign_scored, 'build', side_effect=AssertionError('must skip')):
        result = runner.score_logic_data(path, logic)
    assert result['horses'] == baseline['horses']
    assert 'foreign_scored' not in result


def test_foreign_neutral_distance_keeps_verdict(tmp_path):
    from hkjc_racing_engine import foreign_scored, foreign_shadow   # 入分開關開住時嘅路徑
    path, logic = fixture(tmp_path)
    logic['horses']['1']['horse_code'] = 'J801'
    def assess(horses, *args, **kwargs):
        horses['1']['foreign_assessment'] = {'score': 80}
        a = horses['1']['python_auto']
        a['ability_score_raw'] -= a['distance_suitability_adjustment']['raw_adjustment']
        a['distance_suitability_adjustment']['raw_adjustment'] = 0
        a['matrix_scores']['distance_fit'] = 60
    with patch.object(auto, '_get_profile_scraper', return_value=None), \
            patch.object(foreign_scored, 'FOREIGN_SCORE_LIVE', True), \
            patch.object(foreign_shadow, 'apply', side_effect=assess):
        result = auto.HKJCAutoOrchestrator(path).score_logic_data(path, logic)
    assert result is not None and result['python_auto_verdict']
    assert result['horses']['1']['python_auto']['matrix_scores']['distance_fit'] == 60


def test_foreign_paper_never_changes_official_result(tmp_path, capsys):
    """D20：正式分 = 完全唔做 apply_live；紙上記錄齊；紙上失敗只係冇記錄。"""
    from hkjc_racing_engine import foreign_scored
    path, logic = fixture(tmp_path)
    logic['horses']['1']['horse_code'] = 'J801'
    runner = auto.HKJCAutoOrchestrator(path)
    assert foreign_scored.FOREIGN_SCORE_LIVE is False
    def official(result):
        return {n: {k: v for k, v in h['python_auto'].items() if k != 'summary'} for n, h in result['horses'].items()}
    with patch.object(auto, '_get_profile_scraper', return_value=None):
        result = runner.score_logic_data(path, logic)
        with patch.object(foreign_scored, 'apply_live', side_effect=RuntimeError('paper boom')):
            failed = runner.score_logic_data(path, {**logic, 'foreign_scored': {'horses': {'stale': {}}}})
    assert official(result) == official(failed)
    assert result['python_auto_verdict'] == failed['python_auto_verdict']
    assert 'foreign_scored' not in failed and 'paper boom' in capsys.readouterr().out
    row = result['foreign_scored']['horses']['1']
    assert result['foreign_scored']['paper_only'] is True
    assert row['official_rank'] == result['horses']['1']['python_auto']['rank']
    assert row['neutral_rank'] and row['paper_rank']
    assert not any('foreign_live' in h['python_auto'] or '_foreign_neutral_raw' in h['python_auto']
                   for h in result['horses'].values())


def test_foreign_experiment_does_not_claim_stale_blend_is_recomputed():
    from hkjc_racing_engine import model_blend
    from pathlib import Path

    raw = {'1': 70., '2': 69., '3': 68.}
    neutral = {**raw, '1': 60.}
    prob = {'1': .4, '2': .3, '3': .2}
    old_delta = model_blend.deltas(raw, prob, model_blend.frozen())
    new_delta = model_blend.deltas(neutral, prob, model_blend.frozen())
    order = lambda delta: sorted(neutral, key=lambda k: -(neutral[k] + delta[k]))
    assert order(old_delta) != order(new_delta)
    root = next(p for p in Path(__file__).resolve().parents if (p / 'AGENTS.md').is_file())
    report = (root / 'docs/experiments/EXP-20261227-06-hkjc-foreign-forward-52.md').read_text()
    assert '+0.81 [+0.13, +1.75]' in report and '重砌現役六場正式混合加減' in report
    assert '+1.96 [+1.11, +2.72]' not in report


def test_foreign_research_restores_whole_field_neutral_ranking():
    import ast
    from pathlib import Path
    import pytest

    root = next(p for p in Path(__file__).resolve().parents if (p / 'AGENTS.md').is_file())
    source = (root / 'docs/experiments/patches/hkjc_foreign_forward_20261227/fair2.py').read_text()
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == 'neutral_engine_raw')
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<neutral_engine_raw>', 'exec'), namespace)
    restore = namespace['neutral_engine_raw']
    local = {'ability_score_raw': 67.8263, 'shadow_profiles': {'a': {'sip_flags': [
        {'reason': 'foreign_live', 'boost': 0.7031}]}}}
    other = {'ability_score_raw': 67.7044}
    assert restore(local) == pytest.approx(67.1232)
    assert sorted(('3', '7'), key=lambda h: -restore({'3': local, '7': other}[h])) == ['7', '3']
    assert restore(other) == 67.7044
    assert restore({'ability_score_raw': 70, 'trial_score_delta': 1, 'model_blend_delta': 2}) == 67
    assert restore({'ability_score_raw': 70, 'foreign_live': {'neutral_raw': 61}}) == 61
    assert restore(local) == restore(local)
    bad = dict(local, shadow_profiles={**local['shadow_profiles'], 'b': {'sip_flags': [
        {'reason': 'foreign_live', 'boost': 0.2}]}})
    with pytest.raises(ValueError, match='contradictory'):
        restore(bad)
