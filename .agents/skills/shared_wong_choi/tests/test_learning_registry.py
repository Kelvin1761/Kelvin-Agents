import copy
from datetime import datetime, timezone, timedelta
import hashlib
import json
import multiprocessing
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl
import learning_registry as registry
import learning_snapshot_observer as observer
from learning_chain import Chain

NOW = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)

def setup(root):
    t = dsl.TEMPLATES['days_ind']
    arm = dict(domain='au', template_id='days_ind', direction=t['direction'], ruler=t['ruler'], family='au-L4-2027Q1', cohort=[t['atom']], params={}, N=t['N'], min_days=t['min_days'], end_date='2027-12-31')
    family = dict(family_id=arm['family'], domain='au', quarter='2027Q1', alpha=.05, correction='holm', members=[json.loads(json.dumps(dsl.mechanism_key('au', arm['cohort'], arm['direction'])))], sealed_at='2026-12-01T00:00:00Z')
    family['sha256'] = dsl.family_digest(family)
    folder = root / 'learning' / 'families'; folder.mkdir(parents=True)
    (folder / (arm['family'] + '.json')).write_text(json.dumps(family))
    (root / 'learning' / 'hypotheses.jsonl').write_text(json.dumps(dict(id='H-1', born='2026-12-01', domain='au', cohort=arm['cohort'], direction=arm['direction'])) + '\n')
    package = {'signoff': {'reviewer_model': 'gpt-6.2-sol', 'review_sha256': 'a'*64, 'verdict': 'SHIP', 'signed_at': '2026-12-08T01:00:00Z'}, 'metadata': {'arm_id': 'arm-1', 'baseline': 'original', 'source_atomic_sha256': hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(), 'fit_cutoff': '2026-11-30', 'sample_unit': 'horse', 'ordering': 'date then horse', 'cutoff_rule': 'before born'}}
    return arm, package

def run(root, arm, package):
    registry.register(arm, 'H-1', package, root=root, now=NOW)

def test_idempotent_conflict_and_manifest_tamper(tmp_path):
    arm, package = setup(tmp_path)
    first = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW)
    assert registry.register(arm, 'H-1', package, root=tmp_path, now=NOW + timedelta(seconds=1)) == first
    assert len(registry.verify(tmp_path)) == 1
    changed = copy.deepcopy(package); changed['metadata']['baseline'] = 'different'
    with pytest.raises(ValueError, match='conflict'): run(tmp_path, arm, changed)
    manifest = tmp_path / 'learning' / 'arms' / 'arm-1' / (first + '.json')
    manifest.write_bytes(manifest.read_bytes() + b' ')
    with pytest.raises(ValueError, match='manifest'): registry.verify(tmp_path)

def test_tail_deleted_and_event_changed(tmp_path):
    arm, package = setup(tmp_path); run(tmp_path, arm, package)
    path = tmp_path / 'learning' / 'registrations.jsonl'; original = path.read_bytes()
    path.write_bytes(b'')
    with pytest.raises(ValueError): registry.verify(tmp_path)
    path.write_bytes(original.replace(b'arm-1', b'arm-2'))
    with pytest.raises(ValueError): registry.verify(tmp_path)

def test_interrupted_before_link(tmp_path, monkeypatch):
    arm, package = setup(tmp_path)
    original = registry.os.link
    def crash(*args): raise OSError('power loss')
    monkeypatch.setattr(registry.os, 'link', crash)
    with pytest.raises(OSError): run(tmp_path, arm, package)
    assert not list((tmp_path / 'learning' / 'arms' / 'arm-1').glob('*.json'))
    monkeypatch.setattr(registry.os, 'link', original)
    run(tmp_path, arm, package); assert len(registry.verify(tmp_path)) == 1

def test_concurrent(tmp_path):
    arm, package = setup(tmp_path)
    processes = [multiprocessing.Process(target=run, args=(tmp_path, arm, package)) for _ in range(2)]
    for p in processes: p.start()
    for p in processes: p.join(20); assert p.exitcode == 0
    assert len(registry.verify(tmp_path)) == 1

def test_signoff_and_late_family(tmp_path):
    arm, package = setup(tmp_path)
    package['signoff']['verdict'] = 'REJECT'
    with pytest.raises(ValueError, match='signoff'): run(tmp_path, arm, package)
    package['signoff']['verdict'] = 'SHIP'
    path = tmp_path / 'learning' / 'families' / (arm['family'] + '.json')
    family = json.loads(path.read_text()); family['sealed_at'] = '2027-01-02T00:00:00Z'; family['sha256'] = dsl.family_digest(family); path.write_text(json.dumps(family))
    with pytest.raises(ValueError, match='family'): run(tmp_path, arm, package)

def test_observations_and_strict_boundary(tmp_path):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    manifest = data / 'Wong Choi NBA Analysis' / '2026-12-08' / '_prediction_snapshots' / 'one' / 'manifest.json'
    manifest.parent.mkdir(parents=True); manifest.write_bytes(b'first')
    for domain in ('AU_Racing', 'HK_Racing'):
        (data / 'Wong Choi Horse Race Analysis' / domain).mkdir(parents=True) 
    sha = hashlib.sha256(b'first').hexdigest()
    assert observer.observe(root=root, data_root=data, now=NOW) == 1
    assert observer.observe(root=root, data_root=data, now=NOW) == 0
    assert not observer.observed_before('nba', sha, NOW, root=root)
    assert observer.observed_before('nba', sha, NOW + timedelta(seconds=1), root=root)
    manifest.write_bytes(b'second')
    assert observer.observe(root=root, data_root=data, now=NOW) == 1
    chain = Chain(root, 'snapshot_observations')
    with chain.locked(): rows = chain.verify()
    assert [x['event'] for x in rows] == ['observe', 'conflict']
    assert not observer.observed_before('nba', hashlib.sha256(b'second').hexdigest(), NOW + timedelta(seconds=1), root=root)
