"""Synthetic TennisExplorer error-code and history-store observations."""
from dataclasses import replace

import pytest

from tennis_wc.sources import ingest_tennisexplorer_history as history
from tennis_wc.sources.providers import tennisexplorer_provider as provider
from test_tennisexplorer_history_sources import _raws, _setup, _stub


@pytest.mark.parametrize('scenario,expected,kind', [
    ('redirect', 'cross_host_redirect', provider.SourceLayoutChanged),
    ('http', 'http_status', RuntimeError),
    ('transport', 'transport_error', TimeoutError),
])
def test_fetch_errors_keep_existing_type_and_add_only_anonymous_code(monkeypatch, scenario, expected, kind):
    from curl_cffi import requests
    class Response:
        url = 'https://www.tennisexplorer.com/results/'
        status_code = 200
        text = '<table class="result"></table>'
    response = Response()
    if scenario == 'redirect':
        response.url = 'https://private-other.invalid/secret'
    if scenario == 'http':
        response.status_code = 503
    failure = TimeoutError('private transport details')
    def get(*args, **kwargs):
        if scenario == 'transport':
            raise failure
        return response
    monkeypatch.setattr(requests, 'get', get)
    with pytest.raises(kind) as error:
        provider.TennisExplorerResultsProvider().fetch_results_for_date('2026-03-01')
    assert error.value.tennis_source_error_code == expected
    assert 'private' not in error.value.tennis_source_error_code
    if scenario == 'transport':
        assert error.value is failure


def test_missing_layout_is_distinct_and_empty_marker_remains_unconfirmed():
    with pytest.raises(provider.SourceLayoutChanged) as error:
        provider.validated_results_page('<html>private wrong layout</html>')
    assert error.value.tennis_source_error_code == 'layout_missing'
    assert provider.validated_results_page('<table class="result"></table>') == ([], 0)


@pytest.mark.parametrize('code', ['cross_host_redirect', 'http_status', 'transport_error'])
def test_history_failure_receipt_has_fixed_code_not_exception_text(tmp_path, monkeypatch, code):
    _setup(tmp_path, monkeypatch)
    class Broken:
        def fetch_results_page_for_date(self, day):
            exc = RuntimeError('private body and url')
            exc.tennis_source_error_code = code
            raise exc
    out = history.ingest_tennisexplorer_history('2026-03-01', provider=Broken())
    event, = out['source_observations']
    assert event['source_error_code'] == code
    assert event['parser_passed'] is None and event['ingestion_state'] == 'failed_before_store'
    assert 'private' not in repr(event)
    assert len(out['errors']) == 1  # legacy exception text is unchanged


def test_history_layout_failure_receipt_has_code(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    stub = _stub()
    page = stub.fetch_results_page_for_date('2026-03-01')
    monkeypatch.setattr(stub, 'fetch_results_page_for_date', lambda day: replace(page, html='<html>bad</html>'))
    out = history.ingest_tennisexplorer_history('2026-03-01', provider=stub)
    event, = out['source_observations']
    assert event['source_error_code'] == 'layout_missing'
    assert event['parser_passed'] is False and event['ingestion_state'] == 'failed_before_store'
    assert len(_raws()) == 1


def test_history_store_failure_preserves_receipt_and_propagates_original_error(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    failure = RuntimeError('private synthetic history error')
    def fail(*args):
        raise failure
    monkeypatch.setattr(history, '_store_history', fail)
    with pytest.raises(RuntimeError) as error:
        history.ingest_tennisexplorer_history('2026-03-01', provider=_stub())
    assert error.value is failure and len(_raws()) == 1
    event = error.value.tennis_source_observation
    assert event['source_error_code'] == 'ingestion_error'
    assert event['parser_passed'] is True and event['parsed_rows'] == 1
    assert event['ingestion_state'] == 'failed_during_store' and event['warning'] is True
    assert 'private' not in repr(event) and 'http' not in repr(event)
