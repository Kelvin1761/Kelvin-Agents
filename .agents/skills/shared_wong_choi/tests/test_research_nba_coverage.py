import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research_nba_coverage as coverage


def pack(tmp_path, rows, end='2026-10-28'):
    folder = tmp_path / 'pack'
    folder.mkdir()
    raw = b''.join(json.dumps(row).encode() + b'\n' for row in rows)
    (folder / 'dev_legs.jsonl').write_bytes(raw)
    manifest = {'dev_end': end, 'legs': {'legs': len(rows)}, 'files': {'dev_legs.jsonl':
                {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}}}
    (folder / 'pack_manifest.json').write_text(json.dumps(manifest))
    return folder


def row(day='2026-10-21'):
    return {'target_date': day, 'game_tag': 'A_B', 'player': 'A', 'market': 'pts',
            'side': 'over', 'line': 10.5, 'p_final': 0.6, 'y': 1, 'actual': 12}


def test_descriptive_result_and_idempotence(tmp_path, monkeypatch):
    source = pack(tmp_path, [row()])
    monkeypatch.setattr(coverage.learning_split, 'read_split', lambda *a: {'keys': ['nba:2026-11-11:A_B:featured'], 'manifest_sha256': 'a' * 64})
    output = tmp_path / 'out'
    first = coverage.run(tmp_path, source, output)
    second = coverage.run(tmp_path, source, output)
    assert first == second
    assert (first['legs'], first['days'], first['game_tags']) == (1, 1, 1)
    assert first['overlap_with_frozen_split_days'] == 0
    assert first['by_market']['pts']['hit_rate'] == 1
    assert first['formal_screening_ready'] is False
    assert len((output / 'learning/research_nba_coverage.jsonl').read_text().splitlines()) == 1


def test_forbidden_dates_rejected_before_row_decode(tmp_path, monkeypatch):
    source = pack(tmp_path, [row('2026-11-01')])
    monkeypatch.setattr(coverage.learning_split, 'read_split', lambda *a: {'keys': [], 'manifest_sha256': 'a' * 64})
    with pytest.raises(ValueError, match='non-dev date'):
        coverage.run(tmp_path, source, tmp_path / 'out')
    assert not (tmp_path / 'out/learning/research_nba_coverage.jsonl').exists()


def test_reject_tampering_and_future_asof(tmp_path, monkeypatch):
    source = pack(tmp_path, [row()])
    monkeypatch.setattr(coverage.learning_split, 'read_split', lambda *a: {'keys': [], 'manifest_sha256': 'a' * 64})
    with pytest.raises(ValueError, match='modified after as-of'):
        coverage.run(tmp_path, source, tmp_path / 'out', as_of=datetime(2026, 10, 29, tzinfo=timezone.utc))
    path = source / 'dev_legs.jsonl'
    path.write_bytes(path.read_bytes().replace(b'0.6', b'0.5'))
    with pytest.raises(ValueError, match='SHA mismatch'):
        coverage.run(tmp_path, source, tmp_path / 'out')


def test_holdout_prefix_stops_before_payload():
    import io
    prefix = b'{"target_date": "2026-11-01"'
    class Guarded(io.BytesIO):
        def read(self, n=-1):
            assert self.tell() < len(prefix), 'holdout payload was read'
            return super().read(n)
        def readline(self, n=-1):
            raise AssertionError('holdout payload was read')
    class FakePath:
        def open(self, mode):
            return Guarded(prefix + b', "sensitive": "must not read"}\n')
    with pytest.raises(ValueError, match='non-dev'):
        coverage._read_legs(FakePath(), '0' * 64, coverage.LATEST_ALLOWED, datetime.now(timezone.utc))
