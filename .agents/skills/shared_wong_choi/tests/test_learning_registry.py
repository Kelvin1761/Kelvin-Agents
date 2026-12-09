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
import learning_proposer as proposer
import learning_snapshot_observer as observer
from learning_chain import Chain

NOW = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)


def test_legacy_proposal_must_be_in_freeze_inventory(tmp_path):
    import learning_split
    proposal = tmp_path / 'learning/proposals/2026Q3/au/old.json'
    proposal.parent.mkdir(parents=True)
    proposal.write_text('{"old": true}')
    digest = hashlib.sha256(proposal.read_bytes()).hexdigest()
    proposal.with_suffix('.sha256').write_text(digest)
    manifest = learning_split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    assert manifest['exempt_proposals'] == [digest]
    assert registry.validate_proposal_split({}, tmp_path, 'au', digest) is None
    for other in (None, 'a' * 64):
        with pytest.raises(ValueError, match='split required'):
            registry.validate_proposal_split({'born': '2000-01-01T00:00:00Z'}, tmp_path, 'au', other)


@pytest.fixture(autouse=True)
def _legacy_registration_unit_tests(monkeypatch):
    # These pre-PR5 unit fixtures use synthetic review hashes; actual bundle
    # verification is exercised separately in test_learning_signoff.py.
    import learning_signoff
    monkeypatch.setattr(learning_signoff, 'verify_bundle', lambda *args: None)


@pytest.fixture(autouse=True)
def isolate_witness_root(monkeypatch, tmp_path):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path / 'control')
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(observer, 'datetime', FixedClock)

def setup(root):
    t = dsl.TEMPLATES['days_ind']
    arm = dict(domain='au', template_id='days_ind', direction=t['direction'], ruler=t['ruler'], family='au-L4-2026Q3', cohort=[t['atom']], params={}, N=t['N'], min_days=t['min_days'], end_date='2027-12-31')
    family = dict(family_id=arm['family'], domain='au', quarter='2026Q3', alpha=.05, correction='holm', members=[json.loads(json.dumps(dsl.mechanism_key('au', arm['cohort'], arm['direction'])))], sealed_at='2026-06-01T00:00:00Z')
    family['sha256'] = dsl.family_digest(family)
    folder = root / 'learning' / 'families'; folder.mkdir(parents=True)
    (folder / (arm['family'] + '.json')).write_text(json.dumps(family))
    (root / 'learning' / 'hypotheses.jsonl').write_text(json.dumps(dict(id='H-1', born='2026-12-01', domain='au', cohort=arm['cohort'], direction=arm['direction'])) + '\n')
    package = {'signoff': {'provenance': {}, 'reviewer_model': 'gpt-6.2-sol', 'review_sha256': 'a'*64, 'verdict': 'SHIP', 'signed_at': '2026-12-08T01:00:00Z'}, 'metadata': {'arm_id': 'arm-1', 'baseline': str(root / 'dev.json'), 'source_atomic_sha256': hashlib.sha256(dsl.ATOMS_PATH.read_bytes()).hexdigest(), 'fit_cutoff': '2026-11-30', 'sample_unit': proposer.RULES['au']['sample_unit'], 'ordering': 'date then horse', 'cutoff_rule': 'before born'}}
    screen = {'generated_at': '2026-11-30T00:00:00Z', 'domain': 'au', 'quarter': '2026Q3', 'exploratory': False, 'presealed': True, 'family': family, 'nominations': [{'member': family['members'][0], 'nomination': 'candidate'}]}
    screen_path = root / 'learning' / 'screens' / '2026Q3' / 'au.json'
    screen_path.parent.mkdir(parents=True); screen_path.write_text(json.dumps(screen))
    base = root / 'dev.json'; base.write_text(json.dumps({'races': [{'date': '2026-06-01'}, {'date': '2026-07-01'}]}))
    base_sha = hashlib.sha256(base.read_bytes()).hexdigest()
    (root / 'learning' / 'power_config.json').write_text(json.dumps({'au': {'base': str(base), 'sha256': base_sha, 'window_end': '2026-06-30'}}))
    path = root / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    path.parent.mkdir(parents=True)
    dev_raw, dev_info = proposer.dev_snapshot(base.read_bytes(), 'au', '2026-06-30')
    dev_path = path.with_suffix('.devdata'); dev_path.write_bytes(dev_raw)
    result_path = root / 'learning' / 'power' / 'arm-1' / 'result.json'
    result_path.parent.mkdir(parents=True)
    result_path.write_text(json.dumps({'arm_id': 'arm-1', 'domain': 'au', 'gap_pp': 5, 'coverage': .2,
                                       'dev_corpus_sha256': hashlib.sha256(dev_raw).hexdigest(),
                                       'runs': {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}}))
    result_sha = hashlib.sha256(result_path.read_bytes()).hexdigest()
    au = proposer._au_registered_arm()
    compiled = au.compile_au_arm({'arm_id': 'arm-1', 'dsl': arm})
    frozen_doc = {'arm_id': 'arm-1', 'same_mechanism_as': compiled.same_mechanism_as, 'terms': [compiled.term.__dict__],
                  'weights': {compiled.term.key: -0.25},
                  'fit': {'fit_cutoff': '2026-11-30', 'devdata_sha256': hashlib.sha256(dev_raw).hexdigest(),
                          'limit_exclusive': '2026-11-30', 'max_date': dev_info['max_date'], 'source': 'prerace_snapshot',
                          'snapshot_sources_sha256': 'd' * 64, 'snapshot_meetings': 1},
                  'program_sha256': au.program_sha256()}
    frozen_sha = au.seal_frozen(root, frozen_doc)
    frozen = {'status': 'sealed', 'sha256': frozen_sha, 'weights': frozen_doc['weights'], 'program_sha256': frozen_doc['program_sha256']}
    proposal = {'domain': 'au', 'quarter': '2026Q3', 'arm_id': 'arm-1', 'dsl': arm, 'metadata': package['metadata'], 'born': '2026-12-01T00:00:00+00:00', 'status': 'power_ok', 'power': {'frozen': frozen, 'result_sha256': result_sha, 'status': 'power_ok', 'pass_rate': .8, 'coverage': .2, 'gap_pp': 5, 'seeds': 100, 'window': 'dev', 'baseline': dict(proposer.window_details(base.read_bytes(), 'au', '2026-06-30'), path=str(base), sha256=base_sha), 'dev_corpus': dict(dev_info, path=str(dev_path), sha256=hashlib.sha256(dev_raw).hexdigest())}, 'screen_sha256': hashlib.sha256(screen_path.read_bytes()).hexdigest()}
    proposal['proposal_sha256'] = proposer.content_digest(proposal)
    path.write_text(json.dumps(proposal))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    package['signoff'].update(proposal_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), power_result_sha256=result_sha,
                              frozen_sha256=frozen_sha)
    import learning_split
    learning_split.freeze_split(root, 'au', ['2026-06-01'], 'test', {})
    return arm, package

def signed_package(root, package):
    import learning_signoff
    path = root / 'learning/proposals/2026Q3/au/arm-1.json'
    from test_learning_signoff import mock_runner
    result = learning_signoff.review_proposal(path, root=root, now=NOW,
        runner=mock_runner(root))
    package.update(signoff=result['signoff'], bundle_sha256=result['bundle_sha256'])
    return package


def run(root, arm, package):
    registry.register(arm, 'H-1', package, root=root, now=NOW, proposal=root / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')

def test_au_horse_unit_requires_new_signoff(tmp_path):
    arm, package = setup(tmp_path)
    package['metadata']['sample_unit'] = 'horse: meeting|race|horse_no'
    with pytest.raises(ValueError, match='re-sign'):
        run(tmp_path, arm, package)


def test_legacy_au_manifest_rejected_on_all_read_paths(tmp_path, monkeypatch):
    arm, package = setup(tmp_path)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW,
                            proposal=tmp_path / 'learning/proposals/2026Q3/au/arm-1.json')
    folder = tmp_path / 'learning/arms/arm-1'
    path = folder / (sha + '.json')
    manifest = json.loads(path.read_bytes())
    manifest['sample_unit'] = 'horse: meeting|race|horse_no'
    raw = json.dumps(manifest).encode()
    old_sha = hashlib.sha256(raw).hexdigest()
    path.unlink()
    (folder / (old_sha + '.json')).write_bytes(raw)
    rows = [{'event': 'register', 'arm_id': 'arm-1', 'manifest_sha256': old_sha,
             'at': manifest['registered_at']}]
    monkeypatch.setattr(Chain, 'verify', lambda self, **kwargs: rows)
    for action in (lambda: registry.verify(tmp_path),
                   lambda: registry.lookup('arm-1', tmp_path),
                   lambda: run(tmp_path, arm, package)):
        with pytest.raises(ValueError, match='re-sign'):
            action()

def test_idempotent_conflict_and_manifest_tamper(tmp_path):
    arm, package = setup(tmp_path)
    first = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert registry.register(arm, 'H-1', package, root=tmp_path, now=NOW + timedelta(seconds=1), proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json') == first
    assert len(registry.verify(tmp_path)) == 1
    changed = copy.deepcopy(package); changed['metadata']['baseline'] = 'different'
    with pytest.raises(ValueError, match='conflict'):
        registry.register(arm, 'H-1', changed, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    manifest = tmp_path / 'learning' / 'arms' / 'arm-1' / (first + '.json')
    manifest.write_bytes(manifest.read_bytes() + b' ')
    with pytest.raises(ValueError, match='manifest'): registry.verify(tmp_path)


def test_au_registered_list_rejects_frozen_tamper_and_broken_chain(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    module = proposer._au_registered_arm()
    good, rejected = module.registered_arms(tmp_path)
    assert len(good) == 1 and not rejected
    chain = Chain(tmp_path, 'registrations')
    with chain.locked():
        rows = chain.verify()
        chain.append(rows, {'event': 'register', 'arm_id': 'bad-arm',
                            'manifest_sha256': 'a' * 64, 'at': NOW.isoformat()})
    good, rejected = module.registered_arms(tmp_path)
    assert len(good) == 1 and [r['arm_id'] for r in rejected] == ['bad-arm']
    sha = good[0]['manifest']['power_report']['frozen']['sha256']
    frozen = tmp_path / 'learning' / 'frozen' / 'arm-1' / (sha + '.json')
    frozen.write_bytes(frozen.read_bytes() + b' ')
    good, rejected = module.registered_arms(tmp_path)
    assert not good and {r['arm_id'] for r in rejected} == {'arm-1', 'bad-arm'}
    assert 'hash mismatch' in rejected[0]['reason']
    chain = tmp_path / 'learning' / 'registrations.jsonl'
    chain.write_bytes(chain.read_bytes()[:-1])
    with pytest.raises(ValueError, match='truncated chain'):
        module.registered_arms(tmp_path)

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
    package = signed_package(tmp_path, package)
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
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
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
    assert not observer.observed_before('nba', sha, NOW + timedelta(seconds=1), root=root)
    assert not observer.observed_before('nba', hashlib.sha256(b'second').hexdigest(), NOW + timedelta(seconds=1), root=root)

def test_nba_live_witness_deduplicates_archive_across_sydney_midnight(tmp_path, monkeypatch):
    data = tmp_path / 'data'; root = tmp_path / 'control'; scheduler = tmp_path / 'scheduler'
    scheduler.mkdir()
    for folder in ('Wong Choi Tennis Analysis', 'Wong Choi NBA Analysis',
                   'Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing'):
        (data / folder).mkdir(parents=True)
    # 13:00 UTC is midnight in Sydney on the following day in December.
    at = datetime(2026, 12, 8, 13, 1, tzinfo=timezone.utc)
    live = scheduler / '2026-12-08 NBA Analysis/_prediction_snapshots/one/manifest.json'
    live.parent.mkdir(parents=True); live.write_bytes(b'live')
    archive = data / 'Wong Choi NBA Analysis/2026-12-08 NBA Analysis/_prediction_snapshots/one/manifest.json'
    archive.parent.mkdir(parents=True); archive.write_bytes(b'live')
    digest = hashlib.sha256(b'live').hexdigest()
    assert observer.observe(root=root, data_root=data, scheduler_root=scheduler, now=at) == 1
    rows = Chain(root, 'snapshot_observations').verify()
    assert [row['event'] for row in rows] == ['observe', 'alias']
    assert rows[0]['path'].startswith('scheduler/')
    monkeypatch.setattr(observer, 'verified_observations', lambda **kwargs: rows)
    assert observer.first_observation('nba', digest, at + timedelta(seconds=1), decision_at=at, root=root) == at
    assert observer.first_observation('nba', digest, at, decision_at=at, root=root) is None
    assert observer.observe(root=root, data_root=data, scheduler_root=scheduler, now=at) == 0

def test_first_observation_requires_decision_before_witness(tmp_path):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    manifest = data / 'Wong Choi NBA Analysis' / 'day' / '_prediction_snapshots' / 'one' / 'manifest.json'
    manifest.parent.mkdir(parents=True); manifest.write_bytes(b'manifest')
    for domain in ('AU_Racing', 'HK_Racing'):
        (data / 'Wong Choi Horse Race Analysis' / domain).mkdir(parents=True)
    sha = hashlib.sha256(b'manifest').hexdigest()
    observer.observe(root=root, data_root=data, now=NOW)
    start = NOW + timedelta(seconds=1)
    assert observer.first_observation('nba', sha, start, decision_at=NOW, root=root) == NOW
    assert observer.first_observation('nba', sha, start, decision_at=start, root=root) is None
    assert observer.first_observation('nba', sha, NOW, decision_at=NOW, root=root) is None

@pytest.mark.parametrize('replacement', ['missing', 'different'])
def test_registered_id_cannot_be_replaced(tmp_path, replacement):
    arm, package = setup(tmp_path)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    path = tmp_path / 'learning' / 'arms' / 'arm-1' / (sha + '.json')
    data = json.loads(path.read_bytes()); path.unlink()
    if replacement == 'different':
        data['baseline'] = 'changed'
        raw = registry.canonical(data).encode()
        (path.parent / (hashlib.sha256(raw).hexdigest() + '.json')).write_bytes(raw)
    with pytest.raises(ValueError): run(tmp_path, arm, package)
    assert len(Chain(tmp_path, 'registrations').verify()) == 1


def test_orphan_retries_sync_before_append(tmp_path, monkeypatch):
    arm, package = setup(tmp_path)
    original = registry.fsync_dir
    def fail(path): raise OSError('sync failure')
    monkeypatch.setattr(registry, 'fsync_dir', fail)
    with pytest.raises(OSError): run(tmp_path, arm, package)
    assert not Chain(tmp_path, 'registrations').log.exists()
    seen = []
    def track(path): seen.append(path); original(path)
    monkeypatch.setattr(registry, 'fsync_dir', track)
    run(tmp_path, arm, package)
    folder = tmp_path / 'learning' / 'arms' / 'arm-1'
    assert seen[:4] == [folder, folder.parent, folder.parent.parent, tmp_path]


def test_head_repair_only_exact_known_interruption(tmp_path):
    chain = Chain(tmp_path, 'test')
    with chain.locked():
        rows = chain.verify(); chain.append(rows, {'event': 'one'})
        previous = chain.head.read_bytes()
        chain.append(rows, {'event': 'two'})
        tail = chain.head.read_bytes()
        chain.head.write_bytes(previous)
        assert len(chain.verify(repair_head=True)) == 2
        assert chain.head.read_bytes() == tail
        chain.head.write_bytes(previous); chain.backup.write_bytes(previous)
        with pytest.raises(ValueError): chain.verify(repair_head=True)
        chain.backup.write_bytes(tail); chain.head.write_text('{"seq":99,"hash":"bad"}')
        with pytest.raises(ValueError): chain.verify(repair_head=True)


def test_first_append_interrupted_after_backup_recovers(tmp_path, monkeypatch):
    import learning_chain
    chain = Chain(tmp_path, 'test')
    original = learning_chain.atomic_replace
    def interrupt(path, raw):
        if path == chain.head: raise OSError('power loss')
        original(path, raw)
    with chain.locked():
        monkeypatch.setattr(learning_chain, 'atomic_replace', interrupt)
        with pytest.raises(OSError): chain.append([], {'event': 'one'})
        monkeypatch.setattr(learning_chain, 'atomic_replace', original)
        with pytest.raises(ValueError): chain.verify()
        assert len(chain.verify(repair_head=True)) == 1
        assert chain.head.read_bytes() == chain.backup.read_bytes()
        chain.backup.unlink()
        with pytest.raises(ValueError): chain.verify(repair_head=True)
        chain.head.unlink()
        with pytest.raises(ValueError): chain.verify(repair_head=True)


@pytest.mark.parametrize('kind', ['dangling_symlink', 'symlink', 'directory'])
def test_first_append_head_nonfile_is_not_repaired(tmp_path, kind):
    chain = Chain(tmp_path, 'test')
    with chain.locked():
        chain.append([], {'event': 'one'})
        chain.head.unlink()
        if kind == 'directory':
            chain.head.mkdir()
        else:
            chain.head.symlink_to(chain.backup if kind == 'symlink' else chain.dir / 'missing')
        with pytest.raises(ValueError, match='invalid chain head'):
            chain.verify(repair_head=True)
        assert chain.head.is_dir() if kind == 'directory' else chain.head.is_symlink()


@pytest.mark.parametrize('bad', [None, {'seq': False, 'hash': '0' * 64},
                               {'seq': 0, 'hash': 'bad'}, {'seq': 0, 'hash': '0' * 64, 'extra': 1}])
def test_invalid_heads_never_repaired(tmp_path, bad):
    chain = Chain(tmp_path, 'test')
    with chain.locked():
        for head in (chain.head, chain.backup): head.write_text(json.dumps(bad))
        with pytest.raises(ValueError): chain.verify(repair_head=True)
        chain.head.unlink(); chain.backup.unlink()
        chain.append([], {'event': 'one'})
        chain.head.write_text(json.dumps(bad))
        with pytest.raises(ValueError): chain.verify(repair_head=True)


def test_scan_permission_error_preserves_status(tmp_path, monkeypatch):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    for domain in ('AU_Racing', 'HK_Racing'):
        (data / 'Wong Choi Horse Race Analysis' / domain).mkdir(parents=True)
    (data / 'Wong Choi NBA Analysis').mkdir(parents=True)
    tennis = data / 'Wong Choi Tennis Analysis'  # non-NBA scan errors stay global (NBA errors pause NBA only)
    observer.observe(root=root, data_root=data, now=NOW)
    status = root / 'learning' / 'snapshot_observer_status.json'
    before = status.read_bytes()
    assert json.loads(before)['state'] == 'succeeded'
    original = observer.os.scandir
    def denied(path):
        if Path(path) == tennis: raise PermissionError('denied')
        return original(path)
    monkeypatch.setattr(observer.os, 'scandir', denied)
    with pytest.raises(PermissionError): observer.observe(root=root, data_root=data, now=NOW + timedelta(seconds=1))
    assert json.loads(status.read_text())['state'] == 'in_progress'
    with pytest.raises(observer.WitnessOffline): observer.verified_observations(root=root)


def test_observer_prunes_skipped_subtrees(tmp_path, monkeypatch):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    au = data / 'Wong Choi Horse Race Analysis' / 'AU_Racing'
    hk = data / 'Wong Choi Horse Race Analysis' / 'HK_Racing'
    nba = data / 'Wong Choi NBA Analysis'
    for home in (au, hk, nba): home.mkdir(parents=True)
    snapshots = nba / 'meeting' / '_prediction_snapshots'
    published = snapshots / 'published' / 'manifest.json'
    published.parent.mkdir(parents=True); published.write_text('published')
    offloaded = au / 'meeting' / '_prediction_snapshots'
    skipped = [snapshots / '.hidden', snapshots / 'unpublished.tmp',
               nba / '.hidden', nba / 'unpublished.tmp', offloaded]
    for folder in skipped:
        nested = folder / '_prediction_snapshots' / 'nested' / 'manifest.json'
        nested.parent.mkdir(parents=True); nested.write_text('must not observe')
    marker = observer.paths.snapshot_offload_marker(offloaded.parent, offloaded.name)
    marker.write_text('{}')
    (nba / 'linked').symlink_to(skipped[2], target_is_directory=True)
    original = observer.os.scandir
    def denied(path):
        if Path(path) in skipped or Path(path) == published.parent:
            raise PermissionError('skipped subtree must not be scanned')
        return original(path)
    monkeypatch.setattr(observer.os, 'scandir', denied)
    assert observer.observe(root=root, data_root=data, now=NOW) == 1
    rows = Chain(root, 'snapshot_observations').verify()
    assert len(rows) == 1 and rows[0]['path'].endswith('/published/manifest.json')
    assert json.loads((root / 'learning' / 'snapshot_observer_status.json').read_text())['state'] == 'succeeded'


def test_observer_denied_snapshot_folder_fails(tmp_path, monkeypatch):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    for domain in ('AU_Racing', 'HK_Racing'):
        (data / 'Wong Choi Horse Race Analysis' / domain).mkdir(parents=True)
    (data / 'Wong Choi NBA Analysis').mkdir(parents=True)
    snapshots = data / 'Wong Choi Tennis Analysis' / 'meeting' / 'Learning_Snapshots'  # non-NBA: global failure
    snapshots.mkdir(parents=True)
    original = observer.os.scandir
    def denied(path):
        if Path(path) == snapshots: raise PermissionError('denied')
        return original(path)
    monkeypatch.setattr(observer.os, 'scandir', denied)
    with pytest.raises(PermissionError): observer.observe(root=root, data_root=data, now=NOW)
    assert json.loads((root / 'learning' / 'snapshot_observer_status.json').read_text())['state'] == 'in_progress'


def test_observer_ignores_unpublished_and_disappearing(tmp_path, monkeypatch):
    data = tmp_path / 'data'; root = tmp_path / 'control'
    (data / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    for domain in ('AU_Racing', 'HK_Racing'):
        (data / 'Wong Choi Horse Race Analysis' / domain).mkdir(parents=True)
    snapshots = data / 'Wong Choi NBA Analysis' / '_prediction_snapshots'
    for name in ('published', '.hidden', '.stamp.tmp', 'stamp.tmp', 'vanished'):
        p = snapshots / name / 'manifest.json'; p.parent.mkdir(parents=True); p.write_text(name)
    (snapshots / 'link').symlink_to(snapshots / 'published', target_is_directory=True)
    original = observer.bounded_regular_read
    def disappearing(path, *args, **kwargs):
        if path.parent.name == 'vanished': raise FileNotFoundError(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(observer, 'bounded_regular_read', disappearing)
    # A vanished NBA manifest pauses NBA only (no NBA rows written); other domains keep their heartbeat.
    observer.observe(root=root, data_root=data, now=NOW)
    rows = Chain(root, 'snapshot_observations').verify()
    assert not [r for r in rows if r.get('domain') == 'nba']
    status = json.loads((Chain(root, 'snapshot_observations').dir / 'snapshot_observer_status.json').read_text())
    assert status['nba_live']['state'] == 'offline'


def test_observation_query_is_read_only_and_fail_closed(tmp_path, monkeypatch):
    root = tmp_path / 'absent'
    with pytest.raises(observer.WitnessOffline):
        observer.observed_before('nba', 'a' * 64, NOW, root=root)
    assert not root.exists()
    monkeypatch.setattr(observer.hypothesis_judge, 'control_root', lambda: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(observer.WitnessOffline):
        observer.observed_before('nba', 'a' * 64, NOW)


def test_au_frozen_fit_must_predate_hypothesis_birth(tmp_path):
    """Sol PR3c-1 r1: no fitted or dev date may be on/after the hypothesis' birth."""
    from datetime import date
    arm, package = setup(tmp_path)
    proposal = json.loads((tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json').read_text())
    args = (tmp_path, 'arm-1', arm, proposal['power'], package['signoff'], package['metadata'])
    registry.verify_au_frozen(*args, date(2026, 12, 1))          # dev data ends 2026-06-01
    with pytest.raises(ValueError, match='window or provenance'):
        registry.verify_au_frozen(*args, date(2026, 6, 1))
    stale = json.loads(json.dumps(proposal['power'])); stale['frozen']['program_sha256'] = '0' * 64
    with pytest.raises(ValueError, match='window or provenance'):
        registry.verify_au_frozen(tmp_path, 'arm-1', arm, stale, package['signoff'], package['metadata'], date(2026, 12, 1))


def test_verify_rechecks_registered_frozen_file(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    registry.verify(tmp_path)
    frozen = next((tmp_path / 'learning' / 'frozen' / 'arm-1').glob('*.json'))
    frozen.write_bytes(frozen.read_bytes() + b' ')
    with pytest.raises(ValueError, match='hash'):
        registry.verify(tmp_path)
    with pytest.raises(ValueError, match='hash'):
        registry.lookup('arm-1', tmp_path)


@pytest.mark.parametrize('field,value', [('max_date', '2026-12-05'), ('max_date', '2026-07-01'), ('program', None),
                                         ('snapshot_sources_sha256', None), ('snapshot_meetings', 0)])
def test_au_frozen_dates_and_program_are_capped(tmp_path, field, value):
    """Sol PR3c-1 r2: fit max_date ≤ dev max_date and < verified fit_cutoff; program SHA required."""
    from datetime import date
    arm, package = setup(tmp_path)
    au = proposer._au_registered_arm()
    proposal = json.loads((tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json').read_text())
    sha = proposal['power']['frozen']['sha256']
    doc = au.load_frozen(tmp_path, 'arm-1', sha)
    if field == 'program': doc.pop('program_sha256')
    elif value is None: doc['fit'].pop(field)
    else: doc['fit'][field] = value
    folder = tmp_path / 'learning' / 'frozen' / 'arm-1'
    for p in folder.glob('*.json'): p.unlink()
    new_sha = au.seal_frozen(tmp_path, doc)
    power = dict(proposal['power'], frozen=dict(proposal['power']['frozen'], sha256=new_sha))
    signoff = dict(package['signoff'], frozen_sha256=new_sha)
    with pytest.raises(ValueError, match='window or provenance|not bound'):
        registry.verify_au_frozen(tmp_path, 'arm-1', arm, power, signoff, package['metadata'], date(2026, 12, 7))


def test_family_closure_snapshots_members_and_blocks_new_registration(tmp_path):
    arm, package = setup(tmp_path)
    closure = registry.close_family(tmp_path, arm['family'])        # 截冊前冇人登記
    assert closure['members'] == [] and registry.close_family(tmp_path, arm['family']) == closure   # 封一次
    with pytest.raises(ValueError, match='family closed'):
        run(tmp_path, arm, package)


def test_family_closure_lists_registered_members(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    closure = registry.close_family(tmp_path, arm['family'])
    assert closure['members'] == ['arm-1'] and closure['chain_seq'] == 1
    run(tmp_path, arm, package)                                      # 已登記 arm 重試照得（唔係新登記）
    with pytest.raises(ValueError, match='family id'):
        registry.family_closed_path(tmp_path, '../x')


def test_family_closure_fails_closed_on_tampered_legacy_row_and_seq_change(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    rows = [json.loads(x) for x in (tmp_path / 'learning' / 'registrations.jsonl').read_text().splitlines()]
    assert rows[0]['family_id'] == arm['family']                       # 新紀錄將家族寫入鏈
    assert registry.close_family(tmp_path, arm['family'], expect_seq=0) is None     # 有新登記插隊 = 唔截
    assert not registry.family_closed_path(tmp_path, arm['family']).exists()
    legacy = dict(rows[0]); legacy.pop('family_id')
    manifest = tmp_path / 'learning' / 'arms' / 'arm-1' / (legacy['manifest_sha256'] + '.json')
    manifest.write_bytes(manifest.read_bytes() + b' ')
    with pytest.raises(ValueError, match='hash mismatch'):
        registry._row_family(tmp_path, legacy)                         # 舊紀錄要核 SHA，唔估
    assert registry.registration_seq(tmp_path) == 1


def test_family_closure_expect_members_only_compares_own_family(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    assert registry.close_family(tmp_path, arm['family'], expect_members=[]) is None      # 本家族多咗 arm-1 = 唔截
    closure = registry.close_family(tmp_path, arm['family'], expect_members=['arm-1'])     # 一致 = 截（唔理鏈長度）
    assert closure['members'] == ['arm-1']


def test_family_members_matches_closure_definition(tmp_path):
    arm, package = setup(tmp_path)
    assert registry.family_members(tmp_path, arm['family']) == []
    run(tmp_path, arm, package)
    members = registry.family_members(tmp_path, arm['family'])
    assert members == ['arm-1'] and registry.family_members(tmp_path, 'other-family') == []
    assert registry.close_family(tmp_path, arm['family'], expect_members=members)['members'] == members


def test_run_if_family_unchanged_checks_members_inside_lock(tmp_path):
    arm, package = setup(tmp_path)
    ran = []
    assert registry.run_if_family_unchanged(tmp_path, arm['family'], [], lambda: ran.append(1)) and ran == [1]
    run(tmp_path, arm, package)
    assert not registry.run_if_family_unchanged(tmp_path, arm['family'], [], lambda: ran.append(2))
    assert ran == [1]


def test_witness_root_cannot_be_overridden(tmp_path):
    with pytest.raises(ValueError, match='untrusted'):
        observer.observe(root=tmp_path / 'fake', data_root=tmp_path)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('au', 'a' * 64, NOW, root=tmp_path / 'fake')


def test_corrupted_witness_chain_is_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    chain = Chain(tmp_path, 'snapshot_observations')
    chain.dir.mkdir()
    chain.checkpoint([])
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(observer, "datetime", FixedClock)
    (chain.dir / "snapshot_observer_status.json").write_text(json.dumps({"state": "succeeded", "completed_at": NOW.isoformat()}))
    assert observer.first_observation('au', 'a' * 64, NOW) is None
    chain.log.write_text('corrupt\n')
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('au', 'a' * 64, NOW)


def test_new_quarter_requires_frozen_verdict_and_records_supersedes(tmp_path):
    arm, package = setup(tmp_path)
    run(tmp_path, arm, package)
    rows = Chain(tmp_path, 'registrations').verify()
    with pytest.raises(ValueError, match='no frozen verdict'):
        registry.superseded_registrations(tmp_path, rows, arm, 'H-other', '2026Q4')
    sha = rows[0]['manifest_sha256']
    manifest = json.loads((tmp_path / 'learning/arms/arm-1' / (sha + '.json')).read_text())
    verdict = {'family': arm['family'], 'family_sha256': manifest['family_digest'],
               'arms': {'arm-1': {'frozen_sha256': manifest['power_report']['frozen']['sha256'],
                                  'evaluation': {'verdict': 'FAIL'}}}}
    target = tmp_path / 'forward_verdicts' / ('learning-' + arm['family'] + '.json')
    target.parent.mkdir(); target.write_text(json.dumps(verdict))
    assert registry.superseded_registrations(tmp_path, rows, arm, 'H-1', '2026Q4') == [
        {'arm_id': 'arm-1', 'manifest_sha256': sha}]
    with pytest.raises(ValueError, match='already registered'):
        registry.superseded_registrations(tmp_path, rows, arm, 'H-1', '2026Q3')


def test_registration_and_proposal_dates_follow_domain_timezone():
    instant = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
    assert registry.registration_day('hkjc', instant).isoformat() == '2026-12-31'
    assert registry.registration_day('au', instant).isoformat() == '2027-01-01'
    assert registry.learning_quota.registration_month('hkjc', instant) == '2026-12'
    assert registry.learning_quota.registration_month('au', instant) == '2027-01'


def test_quota_reconcile_migrates_legacy_hkjc_month(tmp_path):
    quota = registry.learning_quota
    at = '2026-12-31T14:00:00+00:00'
    raw = json.dumps({'arm_id': 'hk-arm', 'registered_at': at, 'dsl': {'domain': 'hkjc'}}).encode()
    sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning/arms/hk-arm'
    folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    quota.reserve(tmp_path, '2027-01', 'hkjc', 'hk-arm', sha, at)
    quota.commit(tmp_path, '2027-01', 'hkjc', 'hk-arm', sha)
    rows = [{'arm_id': 'hk-arm', 'manifest_sha256': sha, 'at': at}]
    quota.reconcile(tmp_path, rows)
    assert [(s['month'], s['domain']) for s in quota.slots(tmp_path)] == [('2026-12', 'hkjc')]
    with pytest.raises(ValueError, match='quota_full'):
        quota.reserve(tmp_path, '2026-12', 'hkjc', 'another', 'a' * 64, at)
    quota.reconcile(tmp_path, rows)


def test_blind_v2_split_policy_consistent(tmp_path):
    candidate = {'split': None}
    obj = {'domain': 'hkjc', 'version': 2}
    assert registry.validate_proposal_split(candidate, tmp_path, 'hkjc', obj=obj) is None


def test_quota_merges_colliding_hong_kong_months(tmp_path):
    quota = registry.learning_quota
    rows = []
    for arm, at, old_month in [('hk-a', '2026-12-01T00:00:00+00:00', '2026-12'),
                                ('hk-b', '2026-12-31T14:00:00+00:00', '2027-01')]:
        raw = json.dumps({'arm_id': arm, 'registered_at': at, 'dsl': {'domain': 'hkjc'}}).encode()
        sha = hashlib.sha256(raw).hexdigest()
        folder = tmp_path / 'learning/arms' / arm
        folder.mkdir(parents=True)
        (folder / (sha + '.json')).write_bytes(raw)
        quota.reserve(tmp_path, old_month, 'hkjc', arm, sha, at)
        quota.commit(tmp_path, old_month, 'hkjc', arm, sha)
        rows.append({'arm_id': arm, 'manifest_sha256': sha, 'at': at})
    quota.reconcile(tmp_path, rows)
    quota.reconcile(tmp_path, rows)
    assert [(x['month'], x['arm_id']) for x in quota.slots(tmp_path)] == [('2026-12', 'hk-a'), ('2026-12', 'hk-b')]
    with pytest.raises(ValueError, match='quota_full'):
        quota.reserve(tmp_path, '2026-12', 'hkjc', 'third', 'a' * 64, rows[0]['at'])


def test_quota_reconcile_does_not_depend_on_hkjc_frozen_file(tmp_path):
    quota = registry.learning_quota
    at = '2026-12-01T00:00:00+00:00'
    raw = json.dumps({'arm_id': 'hk-arm', 'registered_at': at, 'dsl': {'domain': 'hkjc', 'version': 2, 'sample_unit': 'race: meeting|race'}, 'sample_unit': 'race: meeting|race'}).encode()
    sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path / 'learning/arms/hk-arm'
    folder.mkdir(parents=True)
    (folder / (sha + '.json')).write_bytes(raw)
    quota.reconcile(tmp_path, [{'arm_id': 'hk-arm', 'manifest_sha256': sha, 'at': at}])
    assert quota.reserve(tmp_path, '2026-12', 'au', 'au-arm', 'a' * 64, at)
