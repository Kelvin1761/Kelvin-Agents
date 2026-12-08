import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_split as split
import learning_registry as registry
import learning_proposer as proposer


@pytest.mark.parametrize('domain', ['nba', 'tennis'])
def test_fixed_id_must_still_be_eligible_on_export_and_read(tmp_path, domain):
    cutoff = datetime(2026, 12, 2, tzinfo=timezone.utc)
    split.freeze_split(tmp_path, domain, ['1'], 'test', {'settlement_cutoff': cutoff.isoformat()}, generated_at=cutoff)
    good = ({'id': 1, 'day': '2026-11-30', 'state': 'won'} if domain == 'nba'
            else {'id': 1, 'match_date': '2026-11-30', 'result_status': 'WON'})
    good['settled_at'] = '2026-12-01T00:00:00Z'
    bad_date = dict(good, **({'day': '2026-12-01'} if domain == 'nba' else {'match_date': '2026-12-01'}))
    bad_settlement = dict(good, settled_at='2026-12-02T00:00:00Z')
    raw = ''.join(json.dumps(r) + '\n' for r in (good, bad_date, bad_settlement)).encode()
    split.export_dev(tmp_path, domain, raw)
    assert split.read_dev(tmp_path, domain) == [good]
    path = tmp_path / 'learning/splits' / (domain + '.dev.json')
    raw = json.dumps([bad_date]).encode()
    path.write_bytes(raw)
    path.with_suffix('.sha256').write_text(hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match='invalid dev corpus'):
        split.read_dev(tmp_path, domain)


def test_no_split_preserves_legacy_and_partial_split_fails_closed(tmp_path):
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split({}, tmp_path, 'au', 'a' * 64)
    seal = tmp_path / 'learning/splits/au.sha256'
    seal.parent.mkdir(parents=True)
    seal.write_text('a' * 64)
    with pytest.raises(ValueError, match='unavailable or invalid'):
        registry.validate_proposal_split({}, tmp_path, 'au', 'a' * 64)


def test_cli_uses_only_sealed_keys_not_catalog(tmp_path, monkeypatch):
    source, target = tmp_path / 'source', tmp_path / 'target'
    split.freeze_split(source, 'au', ['2024-01-01'], 'official', {})
    monkeypatch.setattr(split.corpus_paths, 'meeting_dirs', lambda *a: pytest.fail('catalog was read'))
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'au', '--control-root', str(target), '--source-control-root', str(source)])
    assert split.main() == 0
    assert split.read_split(target, 'au')['keys'] == ['2024-01-01']


def test_proposal_binds_to_actual_sealed_dev_sha(tmp_path, monkeypatch):
    from test_learning_proposer import prepare, _stub_freeze
    base = prepare(tmp_path, sealed=False)
    split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'official', {})
    sha = split.export_dev(tmp_path, 'au', base.read_bytes())
    path = tmp_path / 'learning/splits/au.dev.json'
    config_path = tmp_path / 'learning/power_config.json'
    config = json.loads(config_path.read_text())
    config['au'].update(base=str(path), sha256='f' * 64)
    config_path.write_text(json.dumps(config))
    now = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=now)[0]
    assert proposal['status'] == 'power_profile_missing'
    assert sha != 'f' * 64


def test_freeze_inventory_only_sealed_existing_domain_proposals(tmp_path):
    def proposal(quarter, domain, name, content, sealed=True):
        path = tmp_path / 'learning/proposals' / quarter / domain / (name + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        if sealed:
            path.with_suffix('.sha256').write_text(digest)
        return digest
    old = proposal('2026Q1', 'au', 'old', b'old')
    proposal('2026Q1', 'au', 'unsealed', b'unsealed', False)
    proposal('2026Q1', 'hkjc', 'other', b'other')
    manifest = split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    new = proposal('2026Q2', 'au', 'new', b'new')
    assert manifest['exempt_proposals'] == [old]
    assert registry.validate_proposal_split({}, tmp_path, 'au', old) is None
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split({}, tmp_path, 'au', new)


def test_freeze_refuses_mismatched_proposal_seal(tmp_path):
    path = tmp_path / 'learning/proposals/2026Q1/au/old.json'
    path.parent.mkdir(parents=True)
    path.write_text('original')
    path.with_suffix('.sha256').write_text('0' * 64)
    with pytest.raises(ValueError, match='proposal seal mismatch'):
        split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    assert not (tmp_path / 'learning/splits/au.json').exists()
