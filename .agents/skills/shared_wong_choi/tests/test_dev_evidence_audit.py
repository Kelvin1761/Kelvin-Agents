import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_evidence_audit as audit


def setup_pack(tmp_path, monkeypatch, rows):
    split = {'keys': ['2021-01-01', '2021-01-02'], 'manifest_sha256': 'a' * 64}
    monkeypatch.setattr(audit.learning_split, 'read_split', lambda *args: split)
    monkeypatch.setattr(audit.learning_snapshot_observer, 'verified_observations', lambda **kwargs: [
        {'domain': 'hkjc', 'event': 'observe', 'observed_at': '2026-12-08T00:00:00Z'}])
    pack = tmp_path / 'pack.json'
    pack.write_text(json.dumps({'schema': 'learning-v2-replay-dev-research/v1', 'domain': 'hkjc',
                                'split_manifest_sha256': 'a' * 64, 'records': rows}, separators=(',', ':')))
    results = tmp_path / 'results'
    results.mkdir()
    return pack, results


def test_audit_reconciles_ids_without_claiming_provenance(tmp_path, monkeypatch):
    pack, results = setup_pack(tmp_path, monkeypatch, [{'date': '2021-01-01', 'race': 1},
                                                        {'date': '2021-01-02', 'race': 1}])
    (results / '2021-01-01_1.html.gz').write_bytes(b'filename only')
    (results / '2021-01-01_2.html.gz').write_bytes(b'filename only')
    (results / '2025-01-01_1.html.gz').write_bytes(b'holdout never opened')
    out = audit.audit_hkjc(tmp_path, pack, results)
    assert out['results_absent_from_replay'] == [{'date': '2021-01-01', 'race': 2}]
    assert out['replay_absent_from_results'] == [{'date': '2021-01-02', 'race': 1}]
    assert out['verified_prerace_races'] == 0
    assert out['unverified_prerace_races'] == 2
    assert not out['formal_screening_ready']


def test_rejects_non_dev_and_duplicate_races(tmp_path, monkeypatch):
    pack, results = setup_pack(tmp_path, monkeypatch, [{'date': '2025-01-01', 'race': 1}])
    with pytest.raises(ValueError, match='non-dev'):
        audit.audit_hkjc(tmp_path, pack, results)
    text = pack.read_text().replace('2025-01-01', '2021-01-01')
    text = text.replace(']}', ',{"date":"2021-01-01","race":1}]}')
    pack.write_text(text)
    with pytest.raises(ValueError, match='duplicate'):
        audit.audit_hkjc(tmp_path, pack, results)
