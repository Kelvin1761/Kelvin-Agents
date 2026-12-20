"""Regression probes use synthetic objects only; they never connect to a source."""
import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('redirect_probe', HERE / 'redirect_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
from tennis_wc.sources.providers import tennisexplorer_provider as te
from tennis_wc.sources import ingest_tennisexplorer_history as history
from tennis_wc import run


def test_wrong_content_and_empty_marker():
    assert not probe.inspect_page('<html>not a scoreboard</html>')['accepted']
    assert probe.inspect_page('<table class="result"></table>') == {
        'accepted': True, 'rows': 0, 'skipped': 0,
        'empty_is_proof_of_no_events': False}
    assert probe.inspect_archive_gate()['archive_gate_allows'] is True


def test_redirect_rejected_and_same_host_wrong_body_rejected(monkeypatch):
    response = types.SimpleNamespace(url='https://www.flashscore.com/', status_code=200, text='<html></html>')
    fake = types.SimpleNamespace(requests=types.SimpleNamespace(get=lambda *a, **k: response))
    monkeypatch.setitem(sys.modules, 'curl_cffi', fake)
    p = te.TennisExplorerResultsProvider()
    with pytest.raises(te.SourceLayoutChanged):
        p._fetch_html('https://www.tennisexplorer.com/results/')
    response.url = 'https://www.tennisexplorer.com/results/'
    assert not probe.inspect_page(p._fetch_html(response.url))['accepted']


def test_invalid_page_stored_as_http_200_before_parser(monkeypatch):
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def commit(self): pass
    date = '2026-01-01'
    url = te.RESULTS_URL.format(year=2026, month=1, day=1)
    page = te.ResultsPage(date, url, '2026-01-02T00:00:00Z', '<html>wrong</html>')
    provider = types.SimpleNamespace(fetch_results_page_for_date=lambda day: page)
    saved = []
    monkeypatch.setattr(history, 'get_connection', lambda: Conn())
    monkeypatch.setattr(history.player_identity, 'ensure_identity_schema', lambda conn: None)
    monkeypatch.setattr(history, 'store_raw_response', lambda *a: saved.append(a) or 7)
    result = history.ingest_tennisexplorer_history(date, provider=provider)
    assert saved[0][4] == 200
    assert result['errors'][0]['phase'] == 'parse'
    assert result['dates'] == 0


def test_tick_reports_returned_source_errors(monkeypatch):
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, *args): return types.SimpleNamespace(fetchone=lambda: (1,))
    import tennis_wc.settle.props as props
    monkeypatch.setattr(run, 'get_connection', lambda: Conn())
    monkeypatch.setattr(run, 'due_featured', lambda conn, now: [{'prop_id': 1, 'dates': {'2026-01-01'}}])
    monkeypatch.setattr(props, 'settle_props', lambda conn: None)
    result = run.settle_finished_featured(datetime(2026, 1, 2, tzinfo=timezone.utc),
        fetch=lambda date: {'tennisexplorer': {'errors': ['synthetic redirect']}})
    assert result['errors'] == ['2026-01-01: source errors (1)']
    assert result['fetch_diagnostics'][0]['state'] == 'source_error'
    assert result['settled'] == 0 and result['due'] == 1


def test_fresh_http_receipt_masks_invalid_content_and_old_cache(tmp_path):
    import sqlite3
    sys.path.insert(0, str(probe.ROOT / '.agents' / 'scripts'))
    import data_health_daily as health
    db = tmp_path / 'synthetic.sqlite'
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE raw_api_responses (id INTEGER PRIMARY KEY, provider_name TEXT, status_code INTEGER, fetched_at TEXT)')
        c.execute('INSERT INTO raw_api_responses VALUES (1, ?, 200, ?)', ('tennisexplorer', '2026-01-01T00:00:00Z'))
    assert health.tennis_provider_last('other-synthetic-source', db=db) is None
    old = health.tennis_provider_last('tennisexplorer', db=db)
    with sqlite3.connect(db) as c:
        # Represents the invalid HTTP-200 page stored before validation above.
        c.execute('INSERT INTO raw_api_responses VALUES (2, ?, 200, ?)', ('tennisexplorer', '2026-01-02T00:00:00Z'))
    latest = health.tennis_provider_last('tennisexplorer', db=db)
    assert latest > old
    assert latest == datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp()


def test_repair_verifier_accepts_succeeded_with_source_warning():
    sys.path.insert(0, str(probe.ROOT / '.agents' / 'scripts'))
    import self_repair
    t = datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp()
    iso = lambda x: datetime.fromtimestamp(x, timezone.utc).isoformat()
    label = 'tennis-wong-choi.daily'
    obj = object.__new__(self_repair.SelfRepair)
    obj.state_ok = True
    obj.now = t + 100
    obj.state = {'pending_verification': {label: {'commit': 'synthetic', 'since': iso(t), 'deployed_at': iso(t)}},
                 'first_seen_migrated': True}
    fresh = {'state': 'succeeded', 'fresh_manifest': True, 'current_run_evidence': True,
             'started_at': iso(t + 10), 'completed_at': iso(t + 20),
             'warnings': ['synthetic TennisExplorer source failure']}
    obj._pending_probe = {label: ('loaded', {'last_exit': 0, 'running': False}, fresh)}
    obj.report = types.SimpleNamespace(skipped=[], unknown=[])
    events = []
    obj._fresh_benign = lambda *a: None
    obj._safe_ledger_event = lambda *a: events.append(a)
    obj._clear_alert_state = lambda *a: None
    obj._queue_event = lambda *a: None
    obj._resolve_llm = lambda *a: None
    obj._record_daily = lambda *a: None
    obj._save_state = lambda: None
    obj.check_verifications()
    assert (label, 'verified_ok', 'synthetic') in events
    assert not obj.state['pending_verification']


def test_tick_exception_diagnostics_are_redacted(monkeypatch):
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, *args): return types.SimpleNamespace(fetchone=lambda: (1,))
    import tennis_wc.settle.props as props
    monkeypatch.setattr(run, 'get_connection', lambda: Conn())
    monkeypatch.setattr(run, 'due_featured', lambda *args: [{'prop_id': 1, 'dates': {'2026-01-01'}}])
    monkeypatch.setattr(props, 'settle_props', lambda conn: None)
    def fail(day):
        raise RuntimeError('private synthetic message')
    out = run.settle_finished_featured(datetime(2026, 1, 2, tzinfo=timezone.utc), fetch=fail)
    assert out['errors'] == ['2026-01-01: RuntimeError']
    assert out['fetch_diagnostics'][0]['state'] == 'exception'
    assert 'private synthetic message' not in repr(out)
