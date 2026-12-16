import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import hkjc_pit_sections_build as build


def test_shadow_write_failure_does_not_block_formal_tables(tmp_path, monkeypatch):
    calls, warnings = [], []
    monkeypatch.setattr(build, 'out_path', lambda: tmp_path / 'sections.json')
    monkeypatch.setattr(build.os.path, 'ismount', lambda _: True)
    monkeypatch.setattr(build.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(build, 'notify', warnings.append)
    monkeypatch.setattr(build, 'load_rows', lambda: [])
    monkeypatch.setattr(build, 'build', lambda _: {'last_date': '2026-12-16'})
    monkeypatch.setattr(build, 'write', lambda _: tmp_path / 'sections.json')
    def fail():
        raise OSError('disk failure')
    monkeypatch.setattr(build, 'write_last200', fail)
    for name in ('debut_events', 'win_ratings_table', 'run_style_table', 'battlefield_table', 'incident_history_table', 'incident_text_table'):
        monkeypatch.setattr(build, name, lambda: {})
    monkeypatch.setattr(build, 'market_history_table', lambda: {'last_date': 'today', 'horses': {}})
    for name in ('write_debut', 'write_market_history', 'write_win_ratings', 'write_run_style', 'write_battlefield', 'write_incident_history', 'write_incident_text'):
        monkeypatch.setattr(build, name, lambda _, name=name: calls.append(name))
    from hkjc_racing_engine import incident_history
    monkeypatch.setattr(incident_history, 'wording_check', lambda _: [])
    assert build.update() == 0
    assert 'write_incident_text' in calls and 'write_market_history' in calls
    assert any('disk failure' in item for item in warnings)
