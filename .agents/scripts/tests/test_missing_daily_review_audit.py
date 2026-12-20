import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location('missing_daily_review_audit', Path(__file__).parents[1] / 'missing_daily_review_audit.py')
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)
NOW = datetime(2026, 12, 19, 14, tzinfo=timezone.utc)  # 20 Dec Sydney
DAY = '2026-12-19'


def numeric(at=None):
    return {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': DAY,
            'generated_at': (at or NOW - timedelta(hours=3)).isoformat(), 'summary': {'legs': 3},
            'reconciliation': {'ok': True, 'legs_settled': 3, 'featured_unsettled': 0}}


def ai(at=None):
    return {'version': 'review-ai-v2', 'domain': 'nba', 'date': DAY, 'status': 'ok',
            'generated_at': (at or NOW - timedelta(hours=2)).isoformat(), 'narrative': 'synthetic'}


def save(tmp, suffix, data):
    (tmp / f'{DAY}.{suffix}').write_text(json.dumps(data))


def reason(tmp, **kwargs):
    return mod.audit(tmp, [DAY], now=NOW, **kwargs)['counts']


def test_missing_complete_stale_and_aggregate(tmp_path):
    assert reason(tmp_path) == {'numeric_missing': 1}
    save(tmp_path, 'json', numeric())
    assert reason(tmp_path) == {'ai_missing': 1}
    save(tmp_path, 'ai.json', ai())
    assert reason(tmp_path) == {'ai_ok': 1}
    save(tmp_path, 'ai.json', ai(NOW - timedelta(hours=4)))
    assert reason(tmp_path) == {'ai_older_than_numeric': 1}
    data = mod.audit(tmp_path, [DAY, '2026-12-20'], now=NOW)
    assert data['counts'] == {'ai_older_than_numeric': 1, 'numeric_missing': 1}
    assert data['diagnostic_only'] is True and DAY not in json.dumps(data)


def test_no_events_reconciliation_and_recent_are_distinct(tmp_path):
    report = numeric()
    report['summary']['legs'] = 0
    save(tmp_path, 'json', report)
    assert reason(tmp_path) == {'numeric_unverified': 1}
    report['reconciliation']['legs_settled'] = 0
    save(tmp_path, 'json', report)
    assert reason(tmp_path) == {'no_numeric_events': 1}
    report = numeric(); report['reconciliation']['featured_unsettled'] = 1
    save(tmp_path, 'json', report)
    assert reason(tmp_path) == {'numeric_unverified': 1}
    save(tmp_path, 'json', numeric(NOW - timedelta(seconds=599)))
    assert reason(tmp_path) == {'numeric_recent': 1}


def test_lock_pending_status_and_invalid_files(tmp_path):
    save(tmp_path, 'json', numeric())
    (tmp_path / f'.{DAY}.ai.lock').touch()
    assert reason(tmp_path) == {'ai_in_progress_or_locked': 1}
    (tmp_path / f'.{DAY}.ai.lock').unlink()
    data = ai(); data.update(status='fallback', writer_pending=True)
    save(tmp_path, 'ai.json', data)
    assert reason(tmp_path) == {'ai_pending_old': 1}
    data['generated_at'] = (NOW - timedelta(minutes=2)).isoformat()
    save(tmp_path, 'ai.json', data)
    assert reason(tmp_path) == {'ai_pending_recent': 1}
    data['domain'] = 'tennis'; save(tmp_path, 'ai.json', data)
    assert reason(tmp_path) == {'ai_invalid': 1}
    (tmp_path / f'{DAY}.ai.json').write_text('{')
    assert reason(tmp_path) == {'ai_invalid': 1}


def test_wrong_dates_timezone_types_and_recent_window(tmp_path):
    report = numeric(); report['generated_at'] = '2026-12-19T00:00:00'
    save(tmp_path, 'json', report)
    assert reason(tmp_path) == {'numeric_invalid': 1}
    report = numeric(); report['summary']['legs'] = True
    save(tmp_path, 'json', report)
    assert reason(tmp_path) == {'numeric_invalid': 1}
    for days in (['2026-12-17'], ['2026-12-21'], [DAY, DAY], []):
        with pytest.raises(ValueError): mod.audit(tmp_path, days, now=NOW)
    with pytest.raises(ValueError): mod.audit(tmp_path, [DAY], now=NOW.replace(tzinfo=None))


def test_symlinks_do_not_get_read(tmp_path):
    external = tmp_path / 'target'; external.write_text(json.dumps(numeric()))
    (tmp_path / f'{DAY}.json').symlink_to(external)
    assert reason(tmp_path) == {'numeric_unreadable': 1}


def test_no_writes_or_data_in_output(tmp_path):
    save(tmp_path, 'json', numeric()); save(tmp_path, 'ai.json', ai())
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    result = reason(tmp_path)
    assert result == {'ai_ok': 1}
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
