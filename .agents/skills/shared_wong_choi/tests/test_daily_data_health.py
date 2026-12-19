import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_data_health as health

NOW = datetime(2026, 12, 19, 8, tzinfo=timezone.utc)


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


def test_midday_and_future_report_are_isolated(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-20', 'generated_at': '2026-12-20T00:00:00+00:00', 'sources': []})
    put(tmp_path / 'runs/au/2026-12-19/morning/12%3A00/attempt-1.json', {
        'completed_at': '2026-12-19T06:00:00+00:00', 'state': 'partial',
        'operations': [{'detail': {'source_payload': {'reason': 'another_run_active_timeout'}}}]})
    r = health.build_report(tmp_path, now=NOW)
    assert next(c for c in r['domains']['au']['checks'] if c['id'] == 'midday_lock')['status'] == 'warning'
    assert all(next(c for c in r['domains'][d]['checks'] if c['id'] == 'sources')['status'] == 'unknown' for d in health.DOMAINS)
    assert str(tmp_path) not in json.dumps(r)


def test_round_zero_and_concurrent_refresh(tmp_path):
    path = tmp_path / 'field_health/tennis.jsonl'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'date': '2026-12-18', 'field': 'evidence.fixture.round', 'n': 122,
                                'fill_rate': 0.0, 'distinct': 0, 'mean': None}) + '\n')
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(lambda _: health.daily_refresh(tmp_path, now=NOW), range(4)))
    assert all(r == reports[0] for r in reports)
    assert json.loads((tmp_path / 'learning/daily_data_health.json').read_text()) == reports[0]
    field = next(c for c in reports[0]['domains']['tennis']['checks'] if c['id'] == 'field_profile')
    assert field['status'] == 'warning'
    assert field['details']['round']['n'] == 122
    assert field['details']['round']['fill_rate'] == 0


def test_hkjc_uses_confirmed_last_race_not_calendar_yesterday(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
        'sources': [{'domain': 'hkjc', 'source': 'HKJC 逐駒分段', 'status': 'ok',
                     'active_reason': '應已覆蓋賽日 2026-12-16'}],
        'stale_jobs': [{'label': 'test', 'level': 'bad'}], 'summary': {'check_errors': ['failure']}})
    put(tmp_path / 'reviews/hkjc/2026-12-16.json', {'domain': 'hkjc', 'date': '2026-12-16',
        'generated_at': '2026-12-16T20:00:00+00:00', 'summary': {'races': 9}})
    result = health.build_report(tmp_path, now=NOW)
    review = next(c for c in result['domains']['hkjc']['checks'] if c['id'] == 'review')
    assert (review['status'], review['date'], review['count']) == ('ok', '2026-12-16', 9)
    assert result['system']['status'] == 'warning'
    assert result['system']['check_errors'] == ['failure']


def test_old_gap_report_is_not_reported_healthy(tmp_path):
    put(tmp_path / 'learning/gap_report.json', {'generated_at': '2026-12-01T00:00:00+00:00',
        'domains': {'au': {'gaps_total': 0, 'gaps': []}}})
    result = health.build_report(tmp_path, now=NOW)
    check = next(c for c in result['domains']['au']['checks'] if c['id'] == 'field_profile')
    assert check['status'] == 'unknown'


def test_dormant_source_prevents_false_missing_review_but_stale_source_does_not(tmp_path):
    path = tmp_path / 'data_health/latest.json'
    report = {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
              'sources': [{'domain': 'nba', 'source': 'schedule', 'status': 'dormant'}]}
    put(path, report)
    result = health.build_report(tmp_path, now=NOW)
    review = next(c for c in result['domains']['nba']['checks'] if c['id'] == 'review')
    assert review['status'] == 'no_events'
    report['date'] = '2026-12-18'
    put(path, report)
    result = health.build_report(tmp_path, now=NOW)
    review = next(c for c in result['domains']['nba']['checks'] if c['id'] == 'review')
    assert review['status'] == 'unknown'


def test_field_check_failure_is_not_green(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
        'sources': [{'domain': 'nba', 'source': 'schedule', 'status': 'ok'}],
        'field_alerts': {'error': 'could not load'}, 'summary': {'check_errors': ['could not load']}})
    result = health.build_report(tmp_path, now=NOW)
    check = next(c for c in result['domains']['nba']['checks'] if c['id'] == 'field_alerts')
    assert check['status'] == 'unknown'
    assert result['system']['status'] == 'warning'
