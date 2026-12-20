"""Synthetic regressions for missing or contradictory runtime evidence."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import missing_daily_review_audit as audit
import runtime_health as health


NOW = datetime(2026, 12, 19, 21, tzinfo=ZoneInfo('Australia/Sydney'))


@pytest.mark.parametrize('reconciliation', [
    {'ok': False, 'legs_settled': 0, 'featured_unsettled': 0},
    {'ok': True, 'legs_settled': 2, 'featured_unsettled': 0},
    {'ok': True, 'legs_settled': 0, 'featured_unsettled': 1},
])
def test_zero_legs_does_not_hide_failed_reconciliation(reconciliation):
    report = {'version': 'post-review-sports-v1', 'domain': 'nba',
              'date': '2026-12-19', 'generated_at': NOW.isoformat(),
              'summary': {'legs': 0}, 'reconciliation': reconciliation}
    assert audit.numeric_status(report, '2026-12-19', NOW) == 'numeric_unverified'


@pytest.mark.parametrize('code', ['ai_in_progress_or_locked', 'numeric_invalid'])
def test_later_good_review_does_not_hide_earlier_unknown(monkeypatch, code, tmp_path):
    runs = [{'target': day, 'state': 'succeeded', 'start': (NOW - timedelta(hours=age)).timestamp()}
            for day, age in [('2026-12-18', 24), ('2026-12-19', 1)]]
    def one_day(root, day, cutoff, name):
        old = day == '2026-12-18'
        return health._metric('nba', name, 'dormant' if old else 'ok', day,
                              code=code if old else 'ai_ok')
    monkeypatch.setattr(health, '_review_day', one_day)
    result = health._review_health(tmp_path, runs, NOW.timestamp())
    assert result['status'] != 'ok'
    assert result['runtime']['code'] == code


def test_running_retry_does_not_hide_earlier_closed_postgame(tmp_path):
    start = NOW.replace(hour=18, minute=30)
    label = 'postgame-20261219-18-30'
    folder = tmp_path / 'runs' / 'nba' / '2026-12-19' / 'postgame' / quote(label, safe='')
    folder.mkdir(parents=True)
    for i, when, state in [(1, start, 'succeeded'), (2, start + timedelta(hours=1), 'running')]:
        row = {'domain': 'nba', 'mode': 'postgame', 'target_date': '2026-12-19',
               'scheduled_slot': label, 'started_at': when.isoformat(), 'state': state,
               'completed_at': (when + timedelta(minutes=10)).isoformat() if state != 'running' else None,
               'operations': []}
        (folder / f'attempt-{i}.json').write_text(json.dumps(row))
    groups, bad = health._runs(tmp_path, 'nba', NOW.timestamp())
    assert bad == 0
    assert any(row['state'] == 'succeeded' for row in groups['postgame', '18:30'])


def test_bad_manifest_keeps_coverage_measurement_visible(monkeypatch, tmp_path):
    monkeypatch.setattr(health, 'SLOTS', {'hkjc': {'prerace': {'10:00': 'first', '11:00': 'second'}}})
    run = {'start': NOW.timestamp(), 'seconds': 1, 'target': '2026-12-19',
           'state': 'succeeded', 'lock': False}
    monkeypatch.setattr(health, '_runs', lambda *args: ({('prerace', '10:00'): [run]}, 1))
    monkeypatch.setattr(health, '_slot_health', lambda *args: health._metric('hkjc', 'slot', 'ok', '', code='ok'))
    monkeypatch.setattr(health, '_hk_comparison_check', lambda *args: health._metric('hkjc', 'comparison', 'ok', '', code='ok'))
    monkeypatch.setattr(health, 'tennis_nights', lambda *args, **kwargs: [])
    result = health.check_slots(tmp_path, NOW.timestamp(), tennis_logs=tmp_path)
    coverage = [row for row in result if row['source'] == '固定時段覆蓋']
    assert len(coverage) == 1
    assert coverage[0]['status'] != 'ok'
