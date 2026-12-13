import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from self_repair_weekly import weekly_self_repair  # noqa: E402


def test_empty_history(tmp_path):
    report = weekly_self_repair(tmp_path, '2026-12-13')
    assert report['success_rate'] is None
    assert report['recorded_actions'] is None


def test_mixed_records_do_not_invent_linked_outcomes(tmp_path):
    (tmp_path / 'self_repair_state.json').write_text(json.dumps({
        'actions': {'2026-12-07': {'kickstart:a': 1, 'llm:all': 3}, '2026-12-08': {'cleaner:offload': 1}},
        'daily_stats': {'2026-12-07': {'opus': ['a'], 'verified': ['b']},
                        '2026-12-08': {'kelvin': ['a', 'c']}}}))
    result = weekly_self_repair(tmp_path, '2026-12-13')
    assert (result['recorded_actions'], result['recorded_verified'], result['recorded_escalated_labels']) == (2, 1, 2)
    assert result['success_rate'] is None
    assert result['attempted'] is None


def test_week_boundary(tmp_path):
    (tmp_path / 'self_repair_state.json').write_text(json.dumps({
        'actions': {'2026-12-06': {'kickstart:a': 1}, '2026-12-07': {'kickstart:b': 2}},
        'daily_stats': {}}))
    assert weekly_self_repair(tmp_path, '2026-12-06')['recorded_actions'] == 1
    result = weekly_self_repair(tmp_path, '2026-12-07')
    assert result['week_start'] == '2026-12-07'
    assert result['recorded_actions'] == 2


def test_ledger_cohort_and_sydney_week(tmp_path):
    events = [
        ('old', 'seen', '2026-12-06T12:00:00+11:00'),
        ('a', 'seen', '2026-12-06T13:30:00+00:00'),  # Monday Sydney
        ('a', 'action', '2026-12-07T01:00:00+11:00'),
        ('a', 'verified_ok', '2026-12-08T01:00:00+11:00'),
        ('a', 'resolved', '2026-12-08T01:00:00+11:00'),
        ('b', 'seen', '2026-12-09T01:00:00+11:00'),
        ('b', 'action', '2026-12-09T01:00:00+11:00'),
        ('b', 'verify_failed', '2026-12-10T01:00:00+11:00'),
        ('b', 'escalated_kelvin', '2026-12-10T01:00:00+11:00'),
        ('old', 'resolved', '2026-12-11T01:00:00+11:00'),
        ('future', 'seen', '2026-12-14T01:00:00+11:00'),
    ]
    (tmp_path / 'self_repair_incidents.jsonl').write_text(''.join(
        json.dumps({'incident_id': i, 'event': event, 'ts': ts}) + '\n' for i, event, ts in events))
    result = weekly_self_repair(tmp_path, '2026-12-13')
    assert [result[k] for k in ('incidents_seen', 'attempted', 'verified_fixed', 'escalated', 'still_open', 'success_rate')] == [2, 2, 1, 1, 1, .5]
    assert weekly_self_repair(tmp_path, '2026-12-20')['success_rate'] is None


def test_corrupt_lines_and_replayed_events_are_skipped(tmp_path):
    seen = {'incident_id': 'a', 'event': 'seen', 'ts': '2026-12-07T01:00:00+11:00', 'event_id': 'same'}
    action = {'incident_id': 'a', 'event': 'action', 'ts': '2026-12-07T02:00:00+11:00', 'event_id': 'action'}
    (tmp_path / 'self_repair_incidents.jsonl').write_text(
        json.dumps(seen) + '\n{broken\n' + json.dumps(seen) + '\n' + json.dumps(action) + '\n')
    result = weekly_self_repair(tmp_path, '2026-12-13')
    assert (result['corrupt_lines'], result['incidents_seen'], result['attempted']) == (1, 1, 1)


def test_invalid_utf8_and_resolved_action_success(tmp_path):
    events = [
        {'incident_id': 'a', 'event': 'seen', 'ts': '2026-12-07T01:00:00+11:00'},
        {'incident_id': 'a', 'event': 'action', 'kind': 'kickstart', 'ts': '2026-12-07T02:00:00+11:00'},
        {'incident_id': 'a', 'event': 'resolved', 'ts': '2026-12-07T03:00:00+11:00'},
        {'incident_id': 'b', 'event': 'seen', 'ts': '2026-12-07T01:00:00+11:00'},
        {'incident_id': 'b', 'event': 'resolved', 'ts': '2026-12-07T03:00:00+11:00'},
    ]
    (tmp_path / 'self_repair_incidents.jsonl').write_bytes(
        b'\xff\n' + b''.join((json.dumps(event) + '\n').encode() for event in events))
    result = weekly_self_repair(tmp_path, '2026-12-13')
    assert (result['corrupt_lines'], result['attempted'], result['verified_fixed'], result['success_rate']) == (1, 1, 1, 1.0)
