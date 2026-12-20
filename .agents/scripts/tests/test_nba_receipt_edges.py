"""Synthetic forward-receipt diagnostics; no production data."""
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_health as health  # noqa: E402
from test_runtime_health import _nba_ready_case, records  # noqa: E402


def receipt(**changes):
    value = {'version': 1, 'active_total': 2, 'active_checked': 2, 'active_deferred': 0,
             'active_failed': 0, 'active_unknown': 0, 'stopped_total': 1, 'stopped_verified': 1,
             'stopped_unverified': 0, 'registered_total': 2, 'registered_errors': 0,
             'registered_mode': 'deferred', 'board_published': True, 'board_error_rows': 0,
             'notifications': 'unverified'}
    value.update(changes)
    return value


@pytest.mark.parametrize('change', [
    {'version': 2}, {'version': True}, {'notifications': 'sent'},
    {'notifications': None}, {'active_failed': True}, {'active_total': 0},
])
def test_unknown_or_malformed_receipt_never_proves_success(change):
    result = health._nba_forward_receipt_state({'tracker_receipt': receipt(**change)})
    assert result['state'] == 'legacy_unverified'
    assert result['sync'] == result['board'] == result['registered'] == 'unverified'


def test_absent_receipt_remains_legacy_unknown():
    result = health._nba_forward_receipt_state({})
    assert result['state'] == 'legacy_unverified'
    assert result['board'] == 'unverified'


def test_written_error_row_is_not_just_an_asynchronous_defer():
    # The writer emits error rows even when the separate registered error count
    # is zero (e.g. its pending judgment or row rendering error).
    result = health._nba_forward_receipt_state({'tracker_receipt': receipt(board_error_rows=1)})
    assert result['board'] == 'published_with_errors'
    assert result['state'] == 'partial'


def test_contradictory_forward_steps_in_one_attempt_do_not_clear_failure(tmp_path):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    bad = {'step': 'forward_tracker', 'status': 'failed', 'at': (start + timedelta(seconds=100)).isoformat()}
    good = {'step': 'forward_tracker', 'status': 'ok', 'at': (start + timedelta(seconds=110)).isoformat(),
            'tracker_receipt': receipt()}
    data['steps'] = [s for s in data['steps'] if s['step'] != 'forward_tracker'] + [bad, good]
    path.write_text(json.dumps(data))
    result = records(tmp_path)['賽後步驟同交付']
    assert result['status'] != 'ok'
    assert result['runtime']['forward_evidence'] != 'deferred'


@pytest.mark.parametrize("key", sorted(health.STEP_NAMES))
def test_contradictory_steps_do_not_disappear_on_second_receipt(tmp_path, key):
    start, path = _nba_ready_case(tmp_path)
    data = json.loads(path.read_text())
    base = {"step": key, "at": (start+timedelta(seconds=5)).isoformat()}
    if key == "market_ledger":
        base["action"] = "settle"
    data["steps"] = [s for s in data["steps"] if s["step"] != key]
    data["steps"] += [dict(base, status="failed"), dict(base, status="ok")]
    path.write_text(json.dumps(data))
    result = records(tmp_path)["賽後步驟同交付"]
    assert result["status"] == "error"
    assert health.STEP_NAMES[key] + "紀錄重複" in result["error"]
