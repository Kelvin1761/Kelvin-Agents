import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_data_health
import research_loop
import research_update_worker as worker


def test_sidecar_error_is_recorded_and_health_only_preserves_it(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    def fail(root):
        raise ValueError('bad fixture')
    monkeypatch.setattr(research_loop, 'daily_refresh', fail)
    result = worker.run(tmp_path)
    assert result['status'] == 'error'
    assert result['tasks']['research_loop']['status'] == 'error'
    result = worker.run(tmp_path, mode='health')
    assert result['tasks']['research_loop']['status'] == 'error'
    assert json.loads((tmp_path / 'learning/research_update_status.json').read_text()) == result


def test_launch_error_is_visible(tmp_path, monkeypatch):
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    def fail(*args, **kwargs):
        raise OSError('unavailable')
    monkeypatch.setattr(worker.subprocess, 'Popen', fail)
    import pytest
    with pytest.raises(OSError):
        worker.launch(tmp_path, mode='all')
    error = json.loads((tmp_path / 'learning/research_update_failure.json').read_text())
    assert error['stage'] == 'launch'
    assert 'unavailable' in error['error']


def test_optional_config_is_explicit_and_passed_to_research(tmp_path, monkeypatch):
    folder = tmp_path / 'learning'
    folder.mkdir()
    (folder / 'research_config.json').write_text(json.dumps({'nba_early_dev_pack': '/tmp/dev'}))
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    seen = []
    def refresh(root, *, config):
        seen.append(config)
        return {'dev_screen': {'status': 'blocked_no_verified_full_dev'}, 'approval_check': 'ok',
                'nba_early_dev_coverage': {'status': 'descriptive_incomplete_dev'}}
    monkeypatch.setattr(research_loop, 'daily_refresh', refresh)
    result = worker.run(tmp_path)
    assert result['status'] == 'ok'
    assert seen == [{'nba_early_dev_pack': '/tmp/dev'}]
    (folder / 'research_config.json').write_text(json.dumps({'nba_early_dev_pack': 'relative'}))
    result = worker.run(tmp_path)
    assert result['tasks']['research_loop']['status'] == 'error'
