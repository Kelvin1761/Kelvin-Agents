"""Synthetic receipt tests: no live data, model changes or notifications."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import nba_forward_tracker as tracker
import nba_daily_schedule as schedule


def fixture(monkeypatch, tmp_path, *, failure=None, publish_failure=False):
    test = tracker.ForwardTest('synthetic', 'private label', 'test', 'synthetic', 'A', 'no action')
    tests = (test,)
    class Script:
        def status(self, ledger, analysis):
            if failure:
                raise ValueError('private error text')
            return {'A': {'ready': False, 'checkpoint': {'bets': 10}}}
    def loader(_):
        return Script()
    class Board:
        def row(self, key, *args, **kwargs):
            return {'key': key, **kwargs}
        def publish(self, *args, **kwargs):
            if publish_failure:
                raise OSError('private path')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', tests)
    monkeypatch.setattr(tracker, '_load', loader)
    monkeypatch.setattr(tracker, '_registered_cached_and_start', lambda: [])
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    receipt = {}
    report = tracker.check(ledger=tmp_path, analysis=tmp_path, reports=tmp_path,
                           notify=lambda *_: (_ for _ in ()).throw(AssertionError('unexpected notify')),
                           tests=tests, loader=loader, receipt=receipt)
    return report, receipt


def test_receipt_reports_real_checks_published_and_registered_deferred(tmp_path, monkeypatch):
    report, receipt = fixture(monkeypatch, tmp_path)
    assert report['synthetic']['ready'] is False
    assert receipt['active_total'] == receipt['active_checked'] == 1
    assert receipt['board_published'] is True and receipt['registered_mode'] == 'deferred'
    assert receipt['notifications'] == 'unverified'
    assert 'private' not in json.dumps(receipt)


def test_arm_and_board_failure_are_visible_without_changing_result(tmp_path, monkeypatch):
    report, receipt = fixture(monkeypatch, tmp_path, failure=True, publish_failure=True)
    assert report['synthetic']['error'].startswith('ValueError')
    assert receipt['active_failed'] == 1 and receipt['board_published'] is False
    assert 'private' not in json.dumps(receipt)


def test_summary_and_board_receipt_emission_does_not_change_step_status(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    def check(**kwargs):
        kwargs['receipt'].update({'version': 1, 'board_published': False})
        return {}
    monkeypatch.setattr(schedule.forward_tracker, 'check', check)
    monkeypatch.setattr(schedule.forward_tracker, 'summary_line', lambda _: 'synthetic')
    steps = []
    schedule._forward_tracker(SimpleNamespace(step=lambda *args, **kw: steps.append((args, kw))))
    assert steps[0][0] == ('forward_tracker', 'ok')
    assert steps[0][1]['tracker_receipt']['board_published'] is False


def test_receipt_bookkeeping_exception_never_changes_tracker_outcome(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, '_tracking_receipt', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('bad')))
    report, receipt = fixture(monkeypatch, tmp_path)
    assert report['synthetic']['ready'] is False
    assert receipt == {'version': 1, 'status': 'unavailable'}


def test_deferred_failed_and_stopped_missing_counts_are_not_full_success():
    active = tracker.ForwardTest('active', 'A', 'A', 'fake', 'A', 'x')
    deferred = tracker.ForwardTest('deferred', 'B', 'B', 'fake', 'B', 'x')
    stopped = tracker.ForwardTest('stopped', 'C', 'C', 'fake', 'C', 'x', stopped=True)
    data = {'active': {'ready': False, 'checkpoint': {'days': 2}},
            'deferred': {'ready': False, 'checkpoint': {'days': 2}, 'blocked_reason': 'private text'},
            'stopped': {'stopped': True, 'frozen_error': 'private error'}}
    registered = [('secret', {'sha': 'private'}, {'error': 'private error'})]
    receipt = tracker._tracking_receipt((active, deferred, stopped), data, registered,
                                        [{'status': 'error'}], True, asynchronous=True)
    assert receipt['active_checked'] == receipt['active_deferred'] == 1
    assert receipt['stopped_unverified'] == receipt['registered_errors'] == receipt['board_error_rows'] == 1
    assert receipt['registered_mode'] == 'deferred' and 'private' not in json.dumps(receipt)


def test_failed_summary_still_records_available_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    def check(**kwargs):
        kwargs['receipt'].update({'version': 1, 'board_published': True})
        return {}
    monkeypatch.setattr(schedule.forward_tracker, 'check', check)
    monkeypatch.setattr(schedule.forward_tracker, 'summary_line', lambda _: (_ for _ in ()).throw(KeyError('synthetic')))
    steps = []
    schedule._forward_tracker(SimpleNamespace(step=lambda *args, **kw: steps.append((args, kw))))
    assert steps[0][0] == ('forward_tracker', 'failed')
    assert steps[0][1]['tracker_receipt']['board_published'] is True


def test_registered_judgment_error_is_counted_while_pending_is_deferred():
    entries = [('x', {}, {'state': 'ready', 'judgment': {'state': 'error', 'detail': 'private'}}),
               ('y', {}, {'state': 'ready', 'judgment': {'state': 'pending'}})]
    receipt = tracker._tracking_receipt((), {}, entries, [], True, asynchronous=True)
    assert receipt['registered_total'] == 2 and receipt['registered_errors'] == 1
    assert receipt['registered_mode'] == 'deferred' and 'private' not in json.dumps(receipt)


def test_scheduler_invokes_real_check_and_delivers_receipt(tmp_path, monkeypatch):
    """Catch scoped changes that deploy the caller without the matching check API."""
    from functools import partial
    import pytest

    seen, steps = [], []
    board = SimpleNamespace(publish=lambda domain, rows, **kw: seen.append((domain, rows)))
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path / 'empty')
    monkeypatch.setattr(tracker, '_forward_board', lambda: board)
    monkeypatch.setattr(tracker, '_registered_cached_and_start', lambda: pytest.fail('unexpected job'))
    monkeypatch.setattr(schedule, 'notify_once', lambda *a, **k: pytest.fail('unexpected notify'))
    monkeypatch.setattr(schedule.forward_tracker, 'check', partial(tracker.check, tests=()))
    schedule._forward_tracker(SimpleNamespace(step=lambda *a, **kw: steps.append((a, kw))))
    assert seen == [('nba', [])]
    assert len(steps) == 1 and steps[0][0] == ('forward_tracker', 'ok')
    receipt = steps[0][1]['tracker_receipt']
    assert receipt['version'] == 1 and receipt['board_published'] is True
    assert receipt['active_total'] == 0
