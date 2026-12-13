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
