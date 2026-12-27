import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research_screen
import research_worklist as worklist


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def row(identity, *, domain='nba', field='x', state='pending_review'):
    return {'id': identity, 'domain': domain, 'state': state,
            'as_of': '2026-11-30T00:00:00Z', 'field': field,
            'condition': {}, 'direction': 'model_under',
            'comparator': {'op': 'gt', 'value': 1}, 'pit_safe': True,
            'mechanism': 'synthetic'}


def setup(tmp_path, rows, monkeypatch):
    # The grammar is separately tested; this isolates source binding and counts.
    monkeypatch.setattr(worklist.learning_specificity, 'validate',
                        lambda item, domain: None if item.get('field') else 'missing')
    path = tmp_path / 'queue.jsonl'
    path.write_text(''.join(json.dumps(item) + '\n' for item in rows))
    screen = research_screen.screen(tmp_path, path, as_of=NOW)
    return path, screen


def inspect(tmp_path, path, screen, **kwargs):
    return worklist.inspect(tmp_path, path, source_version=screen['source_version'],
                            recorded_at=kwargs.get('recorded_at', NOW), as_of=kwargs.get('as_of', NOW))


def test_complete_cross_page_counts_duplicates_without_judging(tmp_path, monkeypatch):
    rows = [row(str(i), field='same') for i in range(501)]
    rows[2]['field'] = None
    rows[3]['state'] = 'underpowered'
    rows.append(row('au', domain='au', field='a'))
    path, screen = setup(tmp_path, rows, monkeypatch)
    assert len(screen['pages']) == 2
    before = {p: p.read_bytes() for p in (tmp_path / 'learning').rglob('*') if p.is_file()}
    result = inspect(tmp_path, path, screen)
    nba = result['domains']['nba']
    assert nba['total'] == 501 and nba['fingerprint_comparable'] == 500
    assert nba['duplicate_rows'] == 499 and nba['fingerprint_unavailable'] == 1
    assert nba['recorded_underpowered'] == 1 and result['evaluated'] == 0
    assert result['model_promotion_allowed'] is False
    assert inspect(tmp_path, path, screen) == result
    assert before == {p: p.read_bytes() for p in (tmp_path / 'learning').rglob('*') if p.is_file()}


def test_mismatched_sources_stale_clock_and_changed_page_fail_closed(tmp_path, monkeypatch):
    path, screen = setup(tmp_path, [row(str(i)) for i in range(501)], monkeypatch)
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen, as_of=NOW - timedelta(seconds=1))
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen, recorded_at=NOW - timedelta(seconds=1))
    original = path.read_bytes()
    path.write_bytes(original + b' ')
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen)
    path.write_bytes(original)
    page = tmp_path / 'learning/research_screen_pages' / (screen['pages'][0]['sha256'] + '.json')
    page.write_bytes(page.read_bytes() + b' ')
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen)


def test_missing_and_conflicting_frozen_evidence_is_not_comparable(tmp_path, monkeypatch):
    rows = [row('a'), row('b'), row('c')]
    rows[1].pop('comparator')
    rows[2]['frozen_rule'] = 'racing_dev_score_v1'
    path, screen = setup(tmp_path, rows, monkeypatch)
    result = inspect(tmp_path, path, screen)['domains']['nba']
    assert result['fingerprint_comparable'] == 1
    assert result['fingerprint_unavailable'] == 2 and result['duplicate_rows'] == 0


def test_inline_receipt_rejects_changed_queue_and_duplicate_ids(tmp_path, monkeypatch):
    path, screen = setup(tmp_path, [row('a')], monkeypatch)
    assert inspect(tmp_path, path, screen)['domains']['nba']['total'] == 1
    path.write_text(json.dumps(row('a')) + '\n' + json.dumps(row('a')) + '\n')
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen)


def test_symlink_queue_and_damaged_chain_rejected(tmp_path, monkeypatch):
    path, screen = setup(tmp_path, [row('a')], monkeypatch)
    link = tmp_path / 'alias'
    link.symlink_to(path)
    with pytest.raises((ValueError, OSError)):
        inspect(tmp_path, link, screen)
    head = tmp_path / 'learning/research_screen.head.json'
    head.write_text('{}')
    with pytest.raises(ValueError):
        inspect(tmp_path, path, screen)


def test_summary_survives_factory_cleanup_without_raw_drafts(tmp_path, monkeypatch):
    path, first = setup(tmp_path, [row('hidden-1'), row('hidden-2')], monkeypatch)
    assert first['worklist'] == inspect(tmp_path, path, first)['domains']
    assert 'hidden-' not in json.dumps(first['worklist'])
    path.unlink()
    cached = research_screen.cached(tmp_path, first['source_version'], as_of=NOW)
    assert first == cached
    assert first['worklist']['nba']['duplicate_rows'] == 1
    assert not (tmp_path / 'learning' / 'lord.jsonl').exists()


def test_version_cannot_silently_relabel_a_different_source(tmp_path, monkeypatch):
    path, first = setup(tmp_path, [row('n')], monkeypatch)
    path.write_text(json.dumps(row('two')))
    with pytest.raises(ValueError, match="same screening version"):
        research_screen.screen(tmp_path, path, as_of=NOW, source_version=first['source_version'])


def test_mixed_input_rejects_reordered_or_incomplete_outcomes():
    intake = worklist.TriageCounts()
    inputs = [row('n'), row('u', domain='au')]
    checked = list(research_screen._outcomes(inputs, set()))
    with pytest.raises(ValueError, match='misaligned'):
        intake.add(inputs, checked[::-1])
    with pytest.raises(ValueError, match='partial'):
        intake.add(inputs, checked[:1])


def test_cached_inline_rows_must_correspond_to_the_counted_domain(tmp_path, monkeypatch):
    _, first = setup(tmp_path, [row('n')], monkeypatch)
    first['outcomes'][0]['domain'] = 'tennis'
    with pytest.raises(ValueError, match='total mismatch'):
        research_screen._receipt(tmp_path, first, None)


def test_cross_version_score_drafts_count_as_duplicate(monkeypatch):
    monkeypatch.setattr(worklist.learning_specificity, 'validate', lambda *_: None)
    rows = [dict(row('a', domain='au'), rule='racing_dev_score_v1'),
            dict(row('b', domain='au'), rule='racing_dev_score_v2')]
    counts = worklist.TriageCounts()
    counts.add(rows, [dict(id=r['id'], domain='au', status='ready') for r in rows])
    assert counts.summary()['au']['duplicate_rows'] == 1
