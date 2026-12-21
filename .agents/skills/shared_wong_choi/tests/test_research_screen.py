import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research_screen


def test_deterministic_triage_and_no_duplicate_event(tmp_path):
    queue = tmp_path / 'queue.jsonl'
    rows = [{'id': 'nba-1', 'domain': 'nba', 'state': 'pending_review',
             'as_of': '2026-01-01T00:00:00+00:00'}]
    queue.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    first = research_screen.screen(tmp_path, queue, as_of=now)
    second = research_screen.screen(tmp_path, queue, as_of=now)
    assert first == second
    assert first['evaluated'] == 0
    assert first['counts'] == {'blocked_no_dev_adapter': 1}
    assert len((tmp_path / 'learning/research_screen.jsonl').read_text().splitlines()) == 1


def test_future_input_is_rejected(tmp_path):
    path = tmp_path / 'queue.jsonl'
    path.write_text(json.dumps({'id': 'x', 'domain': 'au', 'state': 'pending_review',
                                'as_of': '2027-01-01T00:00:00+00:00'}) + '\n')
    with pytest.raises(ValueError):
        research_screen.screen(tmp_path, path, as_of=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert not (tmp_path / 'learning/research_screen.jsonl').exists()


def _queue(tmp_path, n, *, extra=None):
    file = tmp_path / 'queue.jsonl'
    with file.open('w') as out:
        for i in range(n):
            row = {'id': str(i), 'domain': 'nba', 'state': 'pending_review',
                   'as_of': '2026-01-01T00:00:00+00:00', 'padding': ' ' * 4500}
            if i + 1 == n and extra:
                row.update(extra)
            out.write(json.dumps(row) + '\n')
    return file


def test_pages_preserve_all_drafts_check_digests_and_leave_judges_untouched(tmp_path):
    path = _queue(tmp_path, 1001)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert path.stat().st_size > 4 * 1024 * 1024
    report = research_screen.screen(tmp_path, path, as_of=now)
    assert report['counts'] == {'blocked_no_dev_adapter': 1001}
    assert report['evaluated'] == 0 and report['outcomes'] == []
    assert len(report['pages']) == 3
    assert [row['id'] for row in research_screen.read_outcomes(tmp_path, report)] == list(map(str, range(1001)))
    log = tmp_path / 'learning' / 'research_screen.jsonl'
    before = log.read_bytes()
    assert research_screen.screen(tmp_path, path, as_of=now) == report
    assert len(before) < 4096 and before == log.read_bytes()
    page = tmp_path / 'learning' / 'research_screen_pages' / (report['pages'][1]['sha256'] + '.json')
    page.write_bytes(page.read_bytes().replace(b'500', b'501', 1))
    with pytest.raises(ValueError, match='screening page changed'):
        research_screen.cached(tmp_path, report['source_version'], as_of=now)
    assert before == log.read_bytes()


@pytest.mark.parametrize('extra', [{'id': '0'}, {'as_of': '2026-12-02T00:00:00+00:00'},
                                   {'as_of': '2026-11-01'}, {'as_of': None}])
def test_invalid_later_page_does_not_record_partial_success(tmp_path, extra):
    path = _queue(tmp_path, 501, extra=extra)
    with pytest.raises(ValueError):
        research_screen.screen(tmp_path, path, as_of=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert not (tmp_path / 'learning' / 'research_screen.jsonl').exists()
    assert not (tmp_path / 'learning' / 'research_screen_pages').exists()


def test_unbounded_factory_uses_existing_validation_and_deduplication(tmp_path):
    import hypothesis_factory
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    first = hypothesis_factory.build_queue(tmp_path, 'nba', {'items': []}, as_of=now, limit=None)
    again = hypothesis_factory.build_queue(tmp_path, 'nba', {'items': []}, as_of=now, limit=None)
    rows = first['created']
    assert len(rows) > 500 and again['created'] == []
    assert len({r['id'] for r in rows}) == len(rows)
    assert all(r['state'] == 'pending_review' and r['data_status'] == 'needs_data' for r in rows)
    assert len({tuple(sorted(r['condition'])) for r in rows}) >= 6


def test_queue_limits_apply_before_sealing_any_subset(tmp_path,monkeypatch):
    import research_worklist as work
    now = datetime.now(timezone.utc)
    path = _queue(tmp_path, 3)
    monkeypatch.setattr(work, 'MAX_ROWS', 2)
    with pytest.raises(ValueError, match='resource'):
        research_screen.screen(tmp_path, path, as_of=now)
    monkeypatch.setattr(work, 'MAX_ROWS', 10)
    monkeypatch.setattr(work, 'MAX_QUEUE_BYTES', path.stat().st_size - 1)
    with pytest.raises(ValueError, match='resource'):
        research_screen.screen(tmp_path, path, as_of=now)
    assert not (tmp_path / 'learning' / 'research_screen.jsonl').exists()
