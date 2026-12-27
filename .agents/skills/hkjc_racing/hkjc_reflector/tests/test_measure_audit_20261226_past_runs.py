import importlib.util
import json
from pathlib import Path
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'measure_audit_20261226_past_runs.py'
spec = importlib.util.spec_from_file_location('audit_measure', SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_prev_odds_excludes_withdrawals_and_distinguishes_identical_odds(tmp_path):
    folder = tmp_path / '_research_old_season_results'
    folder.mkdir()
    for day, pos, odds in [('2020-09-01', '1', 9), ('2020-09-02', 'DNF', 9),
                           ('2020-09-03', 'WV', 3), ('2020-09-04', '1', 8)]:
        (folder / (day + '.json')).write_text(json.dumps({'1': {'results': [
            {'horse_name': '馬 (K180)', 'pos': pos, 'win_odds': odds}]}}))
    out = mod.measure_prev_odds(tmp_path)
    assert out['target_starts'] == 3
    assert out['records_changed'] == 1
    assert out['odds_changed'] == 0


def test_empty_samples_are_explicitly_unmeasurable(tmp_path):
    with pytest.raises(ValueError, match='樣本'):
        mod.measure_prev_odds(tmp_path)


def test_l400_falls_back_to_raw_when_no_adjustment():
    assert mod._speed({'raw_l400': '23.56'}, {})[1] == 23.56


def test_sectional_rows_reject_future_and_bad_season():
    with pytest.raises(mod.HoldoutLeak):
        mod._validate_sectional_rows([{'date': '2024-08-01', 'season': 2023}])
    with pytest.raises(ValueError):
        mod._validate_sectional_rows([{'date': '2024-07-31', 'season': 2024}])
    mod._validate_sectional_rows([{'date': '2024-07-31', 'season': 2023}])


def test_measure_uses_validated_dev_table_and_restores_cache(tmp_path, monkeypatch):
    from hkjc_racing_engine import pit_sections
    import sys
    sys.path.insert(0, str(mod.REPO / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts"))
    import hkjc_pit_sections_build
    original = {'formal': True}
    dev = {'standards': {}}
    monkeypatch.setattr(pit_sections, '_TABLE', original)
    monkeypatch.setattr(hkjc_pit_sections_build, 'build', lambda rows: dev)
    monkeypatch.setattr(mod, '_measure_past_runs', lambda root: pit_sections.load_table())
    rows = [{'date': '2024-07-31', 'season': 2023}]
    assert mod.measure_past_runs(tmp_path, rows) is dev
    assert pit_sections._TABLE is original
    with pytest.raises(mod.HoldoutLeak):
        mod.measure_past_runs(tmp_path, [{'date': '2024-08-01', 'season': 2023}])
    assert pit_sections._TABLE is original


def test_weight_coverage_reports_missing_and_comparable(tmp_path, monkeypatch):
    import hkjc_auto_orchestrator as orch
    from hkjc_racing_engine import past_runs
    md = tmp_path / '2023-09-10_ShaTin'
    md.mkdir()
    (md / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {'horse_name': '馬', '_data': {}}}}))
    (md / '09-10 Race 1 賽績.md').write_text('form')
    monkeypatch.setattr(past_runs, 'identity_error', lambda *args: None)
    monkeypatch.setattr(past_runs, 'formguide_header', lambda text: {})
    monkeypatch.setattr(past_runs, 'parse_formguide', lambda text: {1: {'today_weight': 122, 'runs': []}})
    monkeypatch.setattr(past_runs, 'attach_entry', lambda data, entry, day, cls, weight: data.update(formguide_today_weight=weight))
    monkeypatch.setattr(past_runs, 'attach', lambda text, horses, ctx, day: None)
    monkeypatch.setattr(orch, '_parse_racecard_meta', lambda text: (None, {'1': {'horse_name': '馬', 'weight': 122}}))
    out = mod._measure_past_runs(tmp_path)
    assert out['weight_coverage']['comparable_horses'] == 0
    assert out['weight_coverage']['status'] == 'unmeasurable'
    (md / '09-10 Race 1 排位表.md').write_text('card')
    out = mod._measure_past_runs(tmp_path)
    assert out['weight_coverage']['comparable_horses'] == 1
    assert out['weight_coverage']['status'] == 'measured'
