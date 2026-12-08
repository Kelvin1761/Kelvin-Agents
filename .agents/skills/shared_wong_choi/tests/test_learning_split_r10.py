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
import learning_sealed_extract as sealed
import learning_snapshot_observer as observer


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


def test_legacy_exemption_requires_exact_archived_sha(tmp_path, monkeypatch):
    candidate = {'born': '2000-01-01T00:00:00Z'}
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split(candidate, tmp_path, 'au', 'b' * 64)
    monkeypatch.setattr(registry, 'LEGACY_PROPOSAL_SHA256', frozenset({'a' * 64}))
    assert registry.validate_proposal_split(candidate, tmp_path, 'au', 'a' * 64) is None
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split(candidate, tmp_path, 'au', 'b' * 64)


def test_proposer_requires_split_before_opening_screen(tmp_path):
    with pytest.raises(FileNotFoundError):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=datetime(2026, 12, 8, tzinfo=timezone.utc))


def test_witness_offline_and_root_is_fixed(monkeypatch, tmp_path):
    # The extractor must not accept a caller-controlled witness root.
    import test_learning_time_join as fixtures
    atom, key, manifest, sources = fixtures._fixture('nba')
    calls = []
    monkeypatch.setattr(sealed, 'WITNESS_ROOT', tmp_path / 'official')
    monkeypatch.setattr(observer, 'observed_before', lambda *a, **kw: calls.append(kw['root']) or None)
    ok, why, evidence = sealed.validate_sealed_extract('nba', atom, key, manifest_bytes=fixtures._raw(manifest), sources=sources, extractor_id='nba-v1', observation_root=tmp_path / 'forged')
    assert not ok and why == ['witness_offline'] and evidence is None
    assert calls == [tmp_path / 'official']


def test_cli_uses_only_sealed_keys_not_catalog(tmp_path, monkeypatch):
    source, target = tmp_path / 'source', tmp_path / 'target'
    split.freeze_split(source, 'au', ['2024-01-01'], 'official', {})
    monkeypatch.setattr(split.corpus_paths, 'meeting_dirs', lambda *a: pytest.fail('catalog was read'))
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'au', '--control-root', str(target), '--source-control-root', str(source)])
    assert split.main() == 0
    assert split.read_split(target, 'au')['keys'] == ['2024-01-01']


def test_proposal_binds_to_actual_sealed_dev_sha(tmp_path, monkeypatch):
    from test_learning_proposer import prepare, _stub_freeze
    base = prepare(tmp_path)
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
