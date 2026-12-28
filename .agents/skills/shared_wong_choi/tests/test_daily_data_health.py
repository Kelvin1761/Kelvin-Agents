import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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


def test_runtime_issue_uses_meeting_date(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-19',
        'generated_at': '2026-12-19T00:00:00+00:00',
        'sources': [{'domain': 'hkjc', 'source': 'schedule', 'status': 'ok'}],
        'runtime_checks': [{'domain': 'hkjc', 'source': 'live', 'status': 'warn',
                            'runtime': {'code': 'hk_live', 'date': '2026-12-18', 'samples': 3, 'races': [1]}}]})
    runtime = check(health.build_report(tmp_path, now=NOW), 'hkjc', 'runtime')
    assert runtime['date'] == '2026-12-18'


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


def check(result, domain, key):
    return next(c for c in result['domains'][domain]['checks'] if c['id'] == key)


def test_unknown_source_empty_report_and_missing_field_alerts(tmp_path):
    path = tmp_path / 'data_health/latest.json'
    report = {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00', 'sources': [],
              'summary': {'check_errors': []}, 'stale_jobs': []}
    put(path, report)
    assert health.build_report(tmp_path, now=NOW)['system']['status'] == 'unknown'
    report['sources'] = [{'domain': 'nba', 'status': 'unrecognized'}]
    put(path, report)
    result = health.build_report(tmp_path, now=NOW)
    assert check(result, 'nba', 'sources')['status'] == 'unknown'
    assert check(result, 'nba', 'field_alerts')['status'] == 'unknown'
    report['sources'].append({'domain': 'nba', 'status': 'dead'})
    report['field_alerts'] = {'nba': [{'field': 'x'}], 'error': 'unreadable'}
    put(path, report)
    result = health.build_report(tmp_path, now=NOW)
    assert check(result, 'nba', 'sources')['status'] == 'warning'
    assert check(result, 'nba', 'field_alerts')['status'] == 'warning'


def test_invalid_gap_counts_are_unknown_and_positive_warning_survives(tmp_path):
    path = tmp_path / 'learning/gap_report.json'
    data = {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
            'domains': {'au': {'gaps': []}}}
    for value in (None, -1, True, '0'):
        data['domains']['au']['gaps_total'] = value
        put(path, data)
        assert check(health.build_report(tmp_path, now=NOW), 'au', 'field_profile')['status'] == 'unknown'
    data['domains']['au'] = {'gaps_total': 2}
    put(path, data)
    assert check(health.build_report(tmp_path, now=NOW), 'au', 'field_profile')['status'] == 'warning'


def test_stale_hkjc_coverage_cannot_select_old_review(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-18', 'generated_at': '2026-12-18T00:00:00+00:00',
        'sources': [{'domain': 'hkjc', 'source': '逐駒分段', 'status': 'ok',
                     'active_reason': '應已覆蓋賽日 2026-12-16'}]})
    put(tmp_path / 'reviews/hkjc/2026-12-16.json', {'domain': 'hkjc', 'date': '2026-12-16',
        'generated_at': '2026-12-16T20:00:00+00:00', 'summary': {'races': 9}})
    assert check(health.build_report(tmp_path, now=NOW), 'hkjc', 'review')['status'] == 'unknown'


def test_bad_midday_details_do_not_crash_or_hide_failed_state(tmp_path):
    path = tmp_path / 'runs/au/2026-12-19/morning/12%3A00/attempt-1.json'
    row = {'completed_at': '2026-12-19T06:00:00+00:00', 'state': 'succeeded',
           'operations': [{'detail': 'invalid'}]}
    put(path, row)
    assert check(health.build_report(tmp_path, now=NOW), 'au', 'midday_lock')['status'] == 'unknown'
    row['state'] = 'failed'
    put(path, row)
    assert check(health.build_report(tmp_path, now=NOW), 'au', 'midday_lock')['status'] == 'failed'


def test_malformed_system_summary_fails_closed(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-19',
        'generated_at': '2026-12-19T00:00:00+00:00', 'sources': [{'domain': 'au', 'status': 'ok'}],
        'summary': 'bad', 'stale_jobs': []})
    assert health.build_report(tmp_path, now=NOW)['system']['status'] == 'unknown'


def test_midday_same_timestamp_preserves_worst_status_regardless_of_file_order(tmp_path):
    root = tmp_path / 'runs/au/2026-12-19/morning/12%3A00'
    base = {'completed_at': '2026-12-19T06:00:00+00:00', 'operations': []}
    for first, second, expected in [('succeeded', 'failed', 'failed'), ('failed', 'succeeded', 'failed'),
                                    ('succeeded', 'partial', 'warning'), ('succeeded', 'succeeded', 'unknown'),
                                    (['invalid'], 'failed', 'failed')]:
        put(root / 'attempt-1.json', {**base, 'state': first})
        put(root / 'attempt-2.json', {**base, 'state': second})
        assert check(health.build_report(tmp_path, now=NOW), 'au', 'midday_lock')['status'] == expected


def test_midday_salvages_lock_timeout_from_partially_malformed_operations(tmp_path):
    path = tmp_path / 'runs/au/2026-12-19/morning/12%3A00/attempt-1.json'
    row = {'completed_at': '2026-12-19T06:00:00+00:00', 'state': 'succeeded',
           'operations': [None, {'detail': {'source_payload': {'reason': 'another_run_active_timeout'}}},
                          {'detail': 'invalid'}]}
    put(path, row)
    result = check(health.build_report(tmp_path, now=NOW), 'au', 'midday_lock')
    assert result['status'] == 'warning' and '等鎖超時' in result['reason']
    row['state'] = 'failed'
    put(path, row)
    assert check(health.build_report(tmp_path, now=NOW), 'au', 'midday_lock')['status'] == 'failed'


def test_au_sealed_clock_comparison_is_independent_of_price_health():
    day = NOW.date()
    row = dict(day=day.isoformat(), races_expected=53, before_cutoff=False,
               diagnostic_only=True, race_states={'unsealed':37,'legacy_price_unverified':16})
    compare = lambda clocks: health.source_observation(
        'au', dict(row, sealed_timetable_relation=clocks), day)
    found = compare({'same':15, 'changed':1})
    assert found['sealed_timetable_relation'] == dict(same=15, changed=1, abandoned=0, unknown=0)
    assert found['race_states']['verified_fresh'] == 0 and found['race_states']['other'] == 53
    for bad in (None, [], {}, {'same':54}, {'same':53,'changed':1}, {'same':-1},
                {'same':True}, {'unknown':1.0}, {'same':1,'private':1}):
        core = compare(bad)
        assert 'sealed_timetable_relation' not in core
        assert core['race_states'] == found['race_states']


def test_quote_crosscheck_rejects_conflicting_or_unrecognised_counts():
    day = NOW.date()
    row = dict(day=day.isoformat(), diagnostic_only=True, before_cutoff=False, races_expected=4,
               race_states={'verified_fresh': 2, 'verified_stale': 2},
               sealed_timetable_relation={'same': 2, 'changed': 1, 'unknown': 1})
    def audit(x):
        return health.source_observation('au', dict(row, fresh_by_timetable=x), day)
    assert audit({'same': 1, 'changed': 1})['fresh_by_timetable']['same'] == 1
    for fault in ({'same': 1}, {'changed': 2}, {'same': True, 'unknown': 1}, {'untrusted': 2}):
        assert 'fresh_by_timetable' not in audit(fault)


def test_fixed_quote_check_unavailable_is_preserved(tmp_path):
    day = NOW.astimezone(ZoneInfo('Australia/Sydney')).date()
    assert health.source_observation('au', {'code': 'check_unavailable'}, day) == {'code': 'check_unavailable'}
    put(tmp_path / 'data_health/latest.json', {'date': day.isoformat(), 'generated_at': NOW.isoformat(),
        'sources': [{'domain': 'au', 'status': 'ok'}], 'summary': {'check_errors': []},
        'stale_jobs': [], 'source_observations': {'fixed_q': {'code': 'check_unavailable'}}})
    assert health.build_report(tmp_path, now=NOW)['domains']['au']['observation']['code'] == 'check_unavailable'


def test_missing_required_schedule_reaches_dashboard_system(tmp_path):
    put(tmp_path / 'data_health/latest.json', {'date': '2026-12-19', 'generated_at': '2026-12-19T00:00:00+00:00',
        'sources': [{'domain': 'nba', 'source': 'schedule', 'status': 'ok'}], 'stale_jobs': [],
        'required_schedules': {'labels': ['nba'], 'missing': ['nba'], 'invalid': []},
        'summary': {'check_errors': [], 'missing_schedules': 1, 'ok': False}})
    system = health.build_report(tmp_path, now=NOW)['system']
    assert system['status'] == 'warning'
    assert system['stale_jobs'] or system['check_errors']
