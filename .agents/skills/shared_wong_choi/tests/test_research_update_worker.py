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


def test_screen_states_show_execution_separately_from_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    statuses = ['blocked_no_verified_full_dev', 'empty', 'missing_queue', 'invalid_input']
    for state in statuses:
        report = {'dev_screen': {'status': state, 'evaluated': 0,
                                 'counts': {'blocked_full_dev_unverified': 3, 'pending_review': 2}},
                  'approval_check': 'ok', 'nba_early_dev_coverage': {'status': 'not_configured'}}
        monkeypatch.setattr(research_loop, 'daily_refresh', lambda root, report=report: report)
        result = worker.run(tmp_path)
        task = result['tasks']['research_loop']
        expected = 'error' if state == 'invalid_input' else 'ok'
        assert result['status'] == task['status'] == task['execution_status'] == expected
        assert task['research_progress'] == {'state': state, 'evaluated': 0,
                                              'triage_counts': {'blocked_full_dev_unverified': 3,
                                                                'pending_review': 2}}


def test_sanitised_unknown_or_malformed_progress_does_not_leak_or_change_outcome(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    report = {'dev_screen': {'status': 'private-secret', 'evaluated': True,
                             'counts': {'secret-path': 4}, 'outcomes': ['secret-row']},
              'approval_check': 'ok'}
    monkeypatch.setattr(research_loop, 'daily_refresh', lambda root: report)
    task = worker.run(tmp_path)['tasks']['research_loop']
    assert task['status'] == task['execution_status'] == 'ok'
    assert task['research_progress'] == {'state': 'unknown', 'evaluated': None, 'triage_counts': None}
    assert 'secret' not in json.dumps(task['research_progress'])


def test_failure_unknown_and_health_only_preserves_all_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    report = {'dev_screen': {'status': 'blocked_no_verified_full_dev', 'evaluated': 0,
                             'counts': {'blocked_no_dev_adapter': 7}}, 'approval_check': 'ok'}
    monkeypatch.setattr(research_loop, 'daily_refresh', lambda root: report)
    first = worker.run(tmp_path)['tasks']['research_loop']
    monkeypatch.setattr(research_loop, 'daily_refresh', lambda root: (_ for _ in ()).throw(AssertionError('must not run')))
    second = worker.run(tmp_path, mode='health')['tasks']['research_loop']
    assert first == second
    failed = worker.run(tmp_path)['tasks']['research_loop']
    assert failed['execution_status'] == failed['status'] == 'error'
    assert failed['research_progress'] == {'state': 'unknown', 'evaluated': None, 'triage_counts': None}


def test_approval_or_coverage_errors_remain_errors_with_screen_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    for extra in ({'approval_check': 'bad'}, {'approval_check': 'ok',
                    'nba_early_dev_coverage': {'status': 'invalid_or_unavailable'}}):
        report = {'dev_screen': {'status': 'empty', 'evaluated': 0, 'counts': {}}, **extra}
        monkeypatch.setattr(research_loop, 'daily_refresh', lambda root, report=report: report)
        result = worker.run(tmp_path)
        assert result['status'] == 'error'
        task = result['tasks']['research_loop']
        assert task['execution_status'] == 'error'
        assert task['research_progress']['state'] == 'empty'


def test_health_only_with_no_prior_research_does_not_fabricate_status(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_data_health, 'daily_refresh', lambda root: {})
    result = worker.run(tmp_path, mode='health')
    assert 'research_loop' not in result['tasks']
    assert result['status'] == 'ok'


def test_alarm_escapes_source_error_handlers_and_restores_signal():
    import signal
    import pytest
    original = signal.getsignal(signal.SIGALRM)
    def task():
        try:
            signal.raise_signal(signal.SIGALRM)
        except OSError:
            return "mistaken for missing source"
        except Exception:
            return "mistaken for failed optional stage"
    with pytest.raises(TimeoutError, match="time budget"):
        worker._bounded(task, seconds=3)
    assert signal.getsignal(signal.SIGALRM) == original
    assert signal.alarm(0) == 0
    assert worker._bounded(lambda: 1) == 1


def test_launch_skips_when_a_worker_already_holds_the_lock(tmp_path, monkeypatch):
    import fcntl
    from unittest import mock
    import research_update_worker as worker
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    learning = tmp_path / 'learning'
    learning.mkdir()
    with (learning / '.research_update.lock').open('a') as held, \
            mock.patch.object(worker.subprocess, 'Popen') as popen:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert worker.launch(tmp_path, mode='all') is False
        popen.assert_not_called()
        fcntl.flock(held, fcntl.LOCK_UN)
        assert worker.launch(tmp_path, mode='all') is True
        popen.assert_called_once()
