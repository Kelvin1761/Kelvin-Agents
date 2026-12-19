"""Synthetic only; run producer with fake connection and no HTTP."""
import importlib.util
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi' / 'src'))
spec = importlib.util.spec_from_file_location('tennis_source_health', ROOT / '.agents/scripts/tennis_source_health.py')
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)
from tennis_wc.sources import ingest_tennisexplorer_history as corpus
from tennis_wc.sources.providers.tennisexplorer_provider import ResultsPage, RESULTS_URL, SourceLayoutChanged

DAY = '2026-03-02'
REVIEW = '2026-03-01'


def produce(monkeypatch, html=None, fail=False, skipped=False):
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def commit(self): pass
    class Provider:
        def fetch_results_page_for_date(self, day):
            if fail:
                raise SourceLayoutChanged('TennisExplorer redirected to private.example')
            return ResultsPage(day, RESULTS_URL.format(year=2026, month=3, day=1),
                               '2026-03-01T00:00:00+00:00', html)
    monkeypatch.setattr(corpus, 'get_connection', lambda: Conn())
    monkeypatch.setattr(corpus.player_identity, 'ensure_identity_schema', lambda c: None)
    monkeypatch.setattr(corpus, 'store_raw_response', lambda *a: 1)
    monkeypatch.setattr(corpus, '_store_history', lambda *a: {
        'matches': 0, 'rows': 0, 'players_created': 0, 'skipped': int(skipped), 'held_reasons': {}})
    before = datetime.now(timezone.utc) - timedelta(seconds=1)
    result = corpus.ingest_tennisexplorer_history(REVIEW, provider=Provider())
    after = datetime.now(timezone.utc) + timedelta(seconds=1)
    review = {'date': REVIEW, 'stage': 'review', 'error_count': len(result['errors']),
              'errors': [{'source': 'tennisexplorer_history', **e} for e in result['errors']],
              'source_observations': result['source_observations']}
    manifest = {'run_id': 'synthetic', 'domain': 'tennis', 'target_date': DAY, 'started_at': before.isoformat(),
                'completed_at': after.isoformat(), 'operations': [
                    {'detail': {'source_payload': {'source_analyses': [review]}}}]}
    args = {'run_start': before.isoformat(), 'run_end': after.isoformat(), 'day': DAY,
            'review_day': REVIEW, 'source': 'tennisexplorer_history',
            'now': (after + timedelta(seconds=1)).isoformat()}
    return manifest, args


def call(m, args):
    return health.inspect_manifest(m, **args)


def review(m):
    return m['operations'][0]['detail']['source_payload']['source_analyses'][0]


def test_actual_producer_empty_invalid_content_and_redirect(monkeypatch):
    m, a = produce(monkeypatch, '<table class="result"></table>')
    assert call(m, a)['code'] == 'empty_unconfirmed'
    m, a = produce(monkeypatch, '<html>bad</html>')
    assert call(m, a)['code'] == 'parser_failed'
    m, a = produce(monkeypatch, fail=True)
    out = call(m, a)
    assert out['code'] == 'redirect_detected'
    assert 'private' not in repr(out) and out['capture_time'] == 'not_proven'


def test_actual_producer_nonempty_does_not_prove_persistence(monkeypatch):
    def row(identifier, person, sets, games):
        return f'<tr id="{identifier}"><td class="t-name">{person}</td><td class="result">{sets}</td>' + ''.join(f'<td class="score">{g}</td>' for g in games) + '</tr>'
    page = '<table><tr class="head flags"><td class="t-name">Synthetic</td></tr>' + row('r1', 'Person A', '2', (6,6)) + row('r1b', 'Person B', '0', (1,2)) + '</table>'
    m, a = produce(monkeypatch, page)
    out = call(m, a)
    assert out['code'] == 'history_store_completed_nonempty' and out['parsed_rows'] == 1
    assert out['independent_persistence_proven'] is False and out['coverage_proven'] is False
    m, a = produce(monkeypatch, page, skipped=True)
    assert call(m, a)['code'] == 'source_warning'


def test_legacy_scope_clocks_duplicates_and_corruption(monkeypatch):
    m, a = produce(monkeypatch, '<table class="result"></table>')
    old = deepcopy(m)
    del review(old)['source_observations']
    assert call(old, a)['code'] == 'legacy_unverified'
    assert call(m, {**a, 'source': 'tennisexplorer'})['code'] == 'invalid_scope'
    assert call(m, {**a, 'day': '2026-03-03'})['code'] == 'invalid_manifest_scope'
    assert call(m, {**a, 'run_start': '2020-01-01T00:00:00Z'})['code'] == 'run_window_mismatch'
    bad = deepcopy(m); review(bad)['source_observations'] *= 2
    assert call(bad, a)['code'] == 'ambiguous_observation'
    bad = deepcopy(m); review(bad)['source_observations'][0]['observed_at'] = '2000-01-01T00:00:00Z'
    assert call(bad, a)['code'] == 'invalid_observation_time'
    bad = deepcopy(m); review(bad)['source_observations'][0]['parsed_rows'] = True
    assert call(bad, a)['code'] == 'invalid_observation'


def test_error_must_be_attributed_and_never_emit_text(monkeypatch):
    m, a = produce(monkeypatch, fail=True)
    review(m)['errors'][0]['source'] = 'other'
    assert call(m, a)['code'] == 'conflicting_observation'
    review(m)['errors'][0]['source'] = 'tennisexplorer_history'
    review(m)['errors'][0]['error'] = 'different failure with secret'
    assert call(m, a)['code'] == 'source_failure_before_parser'
    assert 'secret' not in repr(call(m, a))


def test_unknown_top_level_failure_and_inconsistent_positive(monkeypatch):
    m, a = produce(monkeypatch, fail=True)
    o = review(m)['source_observations'][0]
    o.update(parser_state='unknown', ingestion_state='failed_unknown_phase')
    review(m)['errors'][0].pop('phase')
    assert call(m, a)['code'] == 'ingestion_failure_unknown_phase'
    m, a = produce(monkeypatch, '<table class="result"></table>')
    review(m)['errors'] = [{'source': 'tennisexplorer_history', 'error': 'private'}]
    review(m)['error_count'] = 1
    assert call(m, a)['code'] == 'conflicting_observation'


def test_oversized_counts_timezone_and_other_target(monkeypatch):
    m, a = produce(monkeypatch, '<table class="result"></table>')
    bad = deepcopy(m)
    review(bad)['source_observations'][0]['parsed_rows'] = 10000001
    assert call(bad, a)['code'] == 'invalid_observation'
    bad = deepcopy(m)
    observed = review(bad)['source_observations'][0]['observed_at']
    d = datetime.fromisoformat(observed).astimezone(timezone(timedelta(hours=1)))
    review(bad)['source_observations'][0]['observed_at'] = d.isoformat()
    assert call(bad, a)['code'] == 'invalid_observation_time'
    assert call(m, {**a, 'review_day': '2026-02-28'})['code'] == 'legacy_unverified'


def make_index(tmp_path, monkeypatch):
    import json
    from urllib.parse import quote
    m, a = produce(monkeypatch, '<table class="result"></table>')
    slot = '18:00'
    key = f'wc:tennis:run:{DAY}:daily:{quote(slot, safe="._-")}'
    m.update(schema_version='wong-choi-run-manifest/v1', mode='daily', scheduled_slot=slot,
             attempt=1, idempotency_key=key, run_id=key + ':attempt-1')
    path = tmp_path / 'runs' / 'tennis' / DAY / 'daily' / quote(slot, safe='._-') / 'attempt-1.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(m))
    return path, m, a


def test_selected_index_and_cli_are_redacted(tmp_path, monkeypatch, capsys):
    path, manifest, args = make_index(tmp_path, monkeypatch)
    kwargs = dict(day=DAY, review_day=REVIEW, source='tennisexplorer_history', now=args['now'])
    assert health.inspect_selected_path(path, **kwargs)['code'] == 'empty_unconfirmed'
    assert health.inspect_selected_path(path.parent, directory=True, **kwargs)['code'] == 'empty_unconfirmed'
    assert health.main(['--manifest', str(path), '--day', DAY, '--review-day', REVIEW, '--now', args['now']]) == 0
    out = capsys.readouterr().out
    assert 'empty_unconfirmed' in out and str(tmp_path) not in out and 'http' not in out


def test_selection_fails_closed_on_retry_identity_or_symlink(tmp_path, monkeypatch):
    import json
    path, manifest, args = make_index(tmp_path, monkeypatch)
    kwargs = dict(day=DAY, review_day=REVIEW, source='tennisexplorer_history', now=args['now'])
    bad = dict(manifest, run_id='other')
    path.write_text(json.dumps(bad))
    assert health.inspect_selected_path(path, **kwargs)['code'] == 'identity_mismatch'
    path.write_text(json.dumps(manifest))
    second = path.parent / 'attempt-2.json'
    second.write_text(json.dumps(manifest))
    assert health.inspect_selected_path(path.parent, directory=True, **kwargs)['code'] == 'ambiguous_selection'
    second.unlink()
    link = path.parent / 'attempt-2.json'
    link.symlink_to(path)
    assert health.inspect_selected_path(link, **kwargs)['code'] == 'invalid_selection'
    path.write_text('{')
    assert health.inspect_selected_path(path, **kwargs)['code'] == 'invalid_selection'


def test_wrong_day_path_and_attempt_are_rejected(tmp_path, monkeypatch):
    import json
    path, manifest, args = make_index(tmp_path, monkeypatch)
    kwargs = dict(day=DAY, review_day=REVIEW, source='tennisexplorer_history', now=args['now'])
    for field, value in [('mode', 'card'), ('attempt', 2), ('idempotency_key', 'wrong')]:
        data = dict(manifest, **{field: value})
        path.write_text(json.dumps(data))
        assert health.inspect_selected_path(path, **kwargs)['code'] == 'identity_mismatch'
    path.write_text(json.dumps(manifest))
    assert health.inspect_selected_path(path, **{**kwargs, 'day': '2026-03-03'})['code'] == 'identity_mismatch'


def test_duplicate_json_and_extra_attempt_fail_closed(tmp_path, monkeypatch):
    path, _, args = make_index(tmp_path, monkeypatch)
    kwargs = dict(day=DAY, review_day=REVIEW, source='tennisexplorer_history', now=args['now'])
    path.write_text('{"schema_version":"a","schema_version":"b"}')
    assert health.inspect_selected_path(path, **kwargs)['code'] == 'invalid_selection'
    (path.parent / 'attempt-corrupt').write_text('x')
    assert health.inspect_selected_path(path.parent, directory=True, **kwargs)['code'] == 'ambiguous_selection'


def previous_fixture(tmp_path, monkeypatch, now, *, fail=False, empty=True):
    import json
    from zoneinfo import ZoneInfo
    syd = ZoneInfo('Australia/Sydney')
    m, _ = produce(monkeypatch, '<table class="result"></table>', fail=fail)
    today = now.astimezone(syd).date()
    run_day = today - timedelta(days=1)
    review_day = today - timedelta(days=2)
    started = datetime(run_day.year, run_day.month, run_day.day, 18, tzinfo=syd)
    m.update(target_date=run_day.isoformat(), mode='daily', scheduled_slot='18:00', attempt=1,
             started_at=started.isoformat(), completed_at=(started + timedelta(minutes=10)).isoformat(),
             schema_version='wong-choi-run-manifest/v1')
    key = f'wc:tennis:run:{run_day.isoformat()}:daily:18%3A00'
    m.update(run_id=key + ':attempt-1', idempotency_key=key)
    r = review(m)
    r['date'] = review_day.isoformat()
    for item in r['source_observations']:
        item['date'] = review_day.isoformat()
        item['observed_at'] = (started + timedelta(minutes=5)).astimezone(timezone.utc).isoformat()
    for item in r['errors']:
        if 'date' in item:
            item['date'] = review_day.isoformat()
    path = tmp_path / 'runs' / 'tennis' / run_day.isoformat() / 'daily' / '18%3A00' / 'attempt-1.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(m))
    return path, m


def test_previous_daily_month_dst_and_unverified_current(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    syd = ZoneInfo('Australia/Sydney')
    now = datetime(2026, 11, 1, 7, 45, tzinfo=syd)
    previous_fixture(tmp_path, monkeypatch, now)
    out = health.audit_previous_daily(tmp_path, now)
    assert (out['run_day'], out['review_day']) == ('2026-10-31', '2026-10-30')
    assert out['code'] == 'empty_unconfirmed'
    assert out['current_run_evidence'] == 'unverified' and out['automatic_alert'] is False
    assert health.audit_previous_daily(tmp_path, now.timestamp())['code'] == 'empty_unconfirmed'


def test_previous_daily_cross_dst_and_redirect(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    now = datetime(2026, 10, 4, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    previous_fixture(tmp_path, monkeypatch, now, fail=True)
    out = health.audit_previous_daily(tmp_path, now)
    assert (out['run_day'], out['review_day']) == ('2026-10-03', '2026-10-02')
    assert out['code'] == 'redirect_detected' and out['current_run_evidence'] == 'unverified'
    assert 'private' not in repr(out)


def test_previous_daily_missing_retry_old_start_and_bad_clock(tmp_path, monkeypatch):
    import json
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 20, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    assert health.audit_previous_daily(tmp_path, now)['code'] == 'missing_selection'
    path, manifest = previous_fixture(tmp_path, monkeypatch, now)
    second = path.parent / 'attempt-2.json'
    second.write_text(json.dumps(manifest))
    assert health.audit_previous_daily(tmp_path, now)['code'] == 'ambiguous_selection'
    second.unlink()
    manifest['started_at'] = '2026-12-18T18:00:00+11:00'
    path.write_text(json.dumps(manifest))
    assert health.audit_previous_daily(tmp_path, now)['code'] == 'outside_scheduled_day'
    assert health.audit_previous_daily(tmp_path, datetime(2026, 12, 20))['code'] == 'invalid_clock_or_root'
    assert health.audit_previous_daily(tmp_path, float('nan'))['code'] == 'invalid_clock_or_root'


def test_previous_daily_does_not_borrow_future_or_other_run(tmp_path, monkeypatch):
    import json
    from zoneinfo import ZoneInfo
    syd = ZoneInfo('Australia/Sydney')
    now = datetime(2026, 12, 20, 7, 45, tzinfo=syd)
    path, manifest = previous_fixture(tmp_path, monkeypatch, now)
    manifest['completed_at'] = (now + timedelta(minutes=1)).isoformat()
    path.write_text(json.dumps(manifest))
    assert health.audit_previous_daily(tmp_path, now)['code'] == 'invalid_run_window'
    manifest['completed_at'] = (now - timedelta(minutes=1)).isoformat()
    manifest['run_id'] = 'stale-other-run'
    path.write_text(json.dumps(manifest))
    assert health.audit_previous_daily(tmp_path, now)['code'] == 'identity_mismatch'


def test_previous_daily_no_reviews_or_events_never_proves_success(tmp_path, monkeypatch):
    import json
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 20, 7, 45, tzinfo=ZoneInfo('Australia/Sydney'))
    path, manifest = previous_fixture(tmp_path, monkeypatch, now)
    del review(manifest)['source_observations']
    path.write_text(json.dumps(manifest))
    out = health.audit_previous_daily(tmp_path, now)
    assert out['code'] == 'legacy_unverified' and out['current_run_evidence'] == 'unverified'
    assert out['automatic_alert'] is False
