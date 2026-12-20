"""Synthetic retry identity and ordering boundaries for runtime health."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import runtime_health as health  # noqa: E402
from test_runtime_health import NOW, manifest  # noqa: E402


def test_closed_newer_production_retry_is_audited_despite_abandoned_old_run(tmp_path, monkeypatch):
    monkeypatch.setattr(health, '_nba_seal', lambda root, logs, live, day, at, **kw: day)
    groups = {('pregame', '21:00'): [
        {'target': '2026-12-20', 'start': 1, 'state': 'running'},
        {'target': '2026-12-20', 'start': 2, 'state': 'succeeded'},
    ]}
    assert health._nba_seals(tmp_path, tmp_path, groups, NOW.timestamp(), tmp_path) == [
        '2026-12-19', '2026-12-20']


@pytest.mark.parametrize('last', ['failed', 'succeeded'])
def test_simultaneous_unordered_opposed_attempts_cannot_choose_success(last):
    base = {'target': '2026-12-19', 'start': NOW.replace(hour=18, minute=30).timestamp(),
            'seconds': 10, 'lock': False, 'timeout': False}
    other = 'succeeded' if last == 'failed' else 'failed'
    runs = [{**base, 'state': other}, {**base, 'state': last}]
    result = health._slot_health('nba', 'postgame', '18:30', runs, NOW.timestamp())
    assert result['status'] != 'ok'


def test_wrong_attempt_number_cannot_be_accepted_as_retry(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    row = manifest(tmp_path, start, mode='postgame', state='succeeded', number=2)
    path = next((tmp_path / 'runs' / 'nba' / row['target_date'] / 'postgame').glob('*/attempt-2.json'))
    row['attempt'] = 1  # Contradicts both the identity and the filename.
    path.write_text(json.dumps(row))
    groups, bad = health._runs(tmp_path, 'nba', NOW.timestamp())
    assert bad == 1
    assert not groups.get(('postgame', '18:30'))


@pytest.mark.parametrize('last', ['failed', 'complete'])
def test_conflicting_hk_comparison_steps_in_same_receipt_are_not_a_pass(last):
    # One prerace writer has one timed scratched_shadow step. Multiple,
    # contradictory steps in the same payload have no proven ordering.
    other = 'failed' if last == 'complete' else 'complete'
    row = {'mode': 'prerace', 'state': 'succeeded', 'operations': [
        {'detail': {'source_payload': {'steps': [
            {'name': 'scratched_shadow', 'result': other, 'seconds': 1},
            {'name': 'scratched_shadow', 'result': last, 'seconds': 2},
        ]}}}]}
    assert health._hk_comparison(row) != 'complete'


@pytest.mark.parametrize('start', [1, 2])
def test_same_time_or_new_running_does_not_unlock_tomorrow(tmp_path, monkeypatch, start):
    monkeypatch.setattr(health, '_nba_seal', lambda root, logs, live, day, at, **kw: day)
    recent = [{'target': '2026-12-20', 'start': start, 'state': 'running'},
              {'target': '2026-12-20', 'start': 1, 'state': 'succeeded'}]
    for batch in (recent, list(reversed(recent))):
        groups = {('pregame', '21:00'): batch}
        assert health._nba_seals(tmp_path, tmp_path, groups, NOW.timestamp(), tmp_path) == ['2026-12-19']


def test_no_three_day_streak_from_retries_on_one_day():
    batch = [{'target': '2026-12-19', 'start': i, 'state': 'succeeded'}
             for i in (3, 1, 2)]
    assert health._daily_runs(batch) == [batch[0]]


@pytest.mark.parametrize("lag, status, comparison, expected", [
    (0, "succeeded", "complete", "comparison_conflict"),
    (1, "failed", None, "comparison_failed"),
    (1, "succeeded", None, "comparison_unverified"),
    (1, "succeeded", "complete", "comparison_complete"),
])
def test_hk_comparison_one_retry_per_day_and_slot(lag, status, comparison, expected):
    base = {"target": "2026-12-19", "start": NOW.timestamp()-30, "state": "succeeded",
            "comparison": "complete"}
    new = {**base, "start": base["start"]+lag, "state": status, "comparison": comparison}
    for ordered in ([base, new], [new, base]):
        result = health._hk_comparison_check({("prerace", "08:00"): ordered}, NOW.timestamp())
        assert result["runtime"]["samples"] == 1 and result["runtime"]["code"] == expected
        assert (result["status"] == "ok") == (expected == "comparison_complete")


def test_severe_review_reason_survives_a_later_warning(tmp_path, monkeypatch):
    def report(_root, day, _cutoff, name):
        state = "warn" if day == "2026-12-19" else "error"
        return health._metric("nba", name, state, day, code="review_"+state)
    monkeypatch.setattr(health, "_review_day", report)
    attempts = [{"state": "succeeded", "start": NOW.timestamp()-1, "target": day}
                for day in ("2026-12-18", "2026-12-19")]
    result = health._review_health(tmp_path, attempts, NOW.timestamp())
    assert result["status"] == "error" and result["runtime"]["affected_days"] == 2
    assert "2026-12-19" in result["error"] and "2026-12-18" in result["error"]
