"""Synthetic guarded NBA writer retry; no AI, live data, messages, or ledger."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
import review_ai as R
from test_existing_retry import DAY, report, seed


def prepare(tmp_path, row):
    (tmp_path / f'{DAY}.json').write_text(json.dumps(row))
    seed(tmp_path)
    return tmp_path / f'{DAY}.ai.json'


def invalid_cases():
    valid = report()
    for key, value in [('domain', 'tennis'), ('date', '2026-12-18'), ('version', 'post-review-v1'),
                       ('version', None), ('generated_at', None), ('generated_at', 'not-a-time'),
                       ('generated_at', '2026-12-19T03:00:00'),
                       ('generated_at', '2026-12-18T12:00:00+00:00'),
                       ('generated_at', '2099-12-19T03:00:00+00:00')]:
        row = copy.deepcopy(valid); row[key] = value
        yield key + '_' + str(value), row
    for value in (None, 0, -1, True, 2.5, '3'):
        row = copy.deepcopy(valid); row['summary']['legs'] = value
        yield 'legs_' + str(value), row
    for key, value in [('ok', False), ('ok', None), ('ok', 1), ('legs_settled', 2),
                       ('legs_settled', True), ('featured_unsettled', 1),
                       ('featured_unsettled', None), ('featured_unsettled', False)]:
        row = copy.deepcopy(valid); row['reconciliation'][key] = value
        yield key + '_' + str(value), row
    for key, value in [('summary', None), ('reconciliation', None)]:
        row = copy.deepcopy(valid); row[key] = value
        yield key + '_missing', row


@pytest.mark.parametrize('case,row', list(invalid_cases()))
def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
    path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
    monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert calls == [], case
    assert result['writer_healed'] == 0 and path.read_bytes() == before


def test_eligible_nba_report_still_retries_and_records_failure(tmp_path, monkeypatch):
    path = prepare(tmp_path, report()); calls = []
    monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'mock offline'))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert len(calls) == result['retried'] == 1
    assert json.loads(path.read_text())['writer_pending'] is True


def test_valid_generated_on_later_day_and_other_offset_is_not_expired(tmp_path, monkeypatch):
    row = report(); row['generated_at'] = '2026-12-19T14:30:00+11:00'
    prepare(tmp_path, row); calls = []
    monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'mock offline'))
    R.retry_pending(today=DAY, root=tmp_path)
    assert len(calls) == 1


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'tennis'])
def test_other_domain_remains_on_existing_path(tmp_path, monkeypatch, domain):
    day = DAY
    (tmp_path / f'{day}.json').write_text(json.dumps({'domain': domain, 'date': day}))
    (tmp_path / f'{day}.ai.json').write_text(json.dumps({'domain': domain, 'status': 'fallback', 'writer_pending': True}))
    calls = []
    monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'mock offline'))
    result = R.retry_pending(today=day, root=tmp_path)
    assert len(calls) == result['retried'] == 1
