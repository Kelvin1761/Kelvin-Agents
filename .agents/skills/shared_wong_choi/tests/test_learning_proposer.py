import json
import hashlib
import multiprocessing
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl
import learning_proposer as proposer
import learning_quota as quota
import learning_registry as registry
import quarterly_screen as screen
from test_learning_registry import setup, signed_package, NOW


def _stub_freeze(root, arm_id, obj, dev_raw, *, fit_cutoff, born, fit_rows=None):
    """Proposer-flow tests use synthetic corpora without runner rows; the real
    fit is covered by test_au_registered_arm. Seal a deterministic frozen doc."""
    au = proposer._au_registered_arm()
    compiled = au.compile_au_arm({'arm_id': arm_id, 'dsl': obj})
    doc = {'arm_id': arm_id, 'same_mechanism_as': compiled.same_mechanism_as, 'terms': [compiled.term.__dict__],
           'weights': {compiled.term.key: -0.25},
           'fit': {'fit_cutoff': fit_cutoff, 'devdata_sha256': hashlib.sha256(dev_raw).hexdigest(),
                   'limit_exclusive': fit_cutoff, 'source': 'prerace_snapshot',
                   'max_date': max(r['date'] for r in json.loads(dev_raw)['races']),
                   'snapshot_sources_sha256': 'd' * 64, 'snapshot_meetings': 1},
           'program_sha256': au.program_sha256()}
    sha = au.seal_frozen(root, doc)
    return None, {'status': 'sealed', 'sha256': sha, 'weights': doc['weights'], 'program_sha256': doc['program_sha256']}


@pytest.fixture(autouse=True)
def _legacy_registration_unit_tests(monkeypatch):
    # These pre-PR5 unit fixtures use synthetic review hashes; actual bundle
    # verification is exercised separately in test_learning_signoff.py.
    import learning_signoff
    monkeypatch.setattr(learning_signoff, 'verify_bundle', lambda *args: None)


@pytest.fixture(autouse=True)
def _stub_au_fit(monkeypatch, request):
    if request.node.originalname not in ('test_zero_eligible_races_is_retryable', 'test_power_eligibility_uses_ruler_rules'):
        monkeypatch.setattr(proposer.learning_power, 'eligible_count', lambda *a: 1)
        monkeypatch.setattr(proposer.learning_power, 'validate_calibration', lambda *a: None)
    if 'real_fit' not in request.keywords and request.node.originalname != 'test_relocation_failure_does_not_seal_proposal_and_can_retry':
        monkeypatch.setattr(proposer, 'freeze_au_weights', _stub_freeze)


def prepare(root, *, coverage=.2, effect=.04, exploratory=False, sealed=True):
    family = screen.make_family('au', '2026Q3', datetime(2026, 6, 1, tzinfo=timezone.utc))
    folder = root / 'learning' / 'families'; folder.mkdir(parents=True)
    (folder / (family['family_id'] + '.json')).write_text(json.dumps(family))
    t = dsl.TEMPLATES['days_ind']
    nom = {'member': json.loads(json.dumps(dsl.mechanism_key('au', [t['atom']], t['direction']))), 'nomination': 'candidate', 'n': int(coverage * 1000), 'effect': effect}
    data = {'generated_at': '2026-12-01T00:00:00Z', 'domain': 'au', 'quarter': '2026Q3', 'exploratory': exploratory, 'presealed': True, 'family': family, 'sample': {'row_count': 1000}, 'nominations': [nom]}
    folder = root / 'learning' / 'screens' / '2026Q3'; folder.mkdir(parents=True)
    (folder / 'au.json').write_text(json.dumps(data))
    base = root / 'dev.json'; base.write_text(json.dumps({'races': [{'date': '2026-06-01', 'meeting': '2026-06-01_Test', 'id': 'dev'}, {'date': '2026-07-01', 'meeting': '2026-07-01_Test', 'id': 'later'}]}))
    (root / 'learning' / 'power_config.json').write_text(json.dumps({'au': {'base': str(base), 'sha256': hashlib.sha256(base.read_bytes()).hexdigest(), 'window_end': '2026-06-30'}}))
    if sealed:
        import learning_split
        learning_split.freeze_split(root, 'au', ['2026-06-01'], 'test', {})
        digest = learning_split.export_dev(root, 'au', base.read_bytes())
        dev = root / 'learning/splits/au.dev.json'
        (root / 'learning/power_config.json').write_text(json.dumps({'au': {'base': str(dev), 'sha256': digest, 'window_end': '2026-06-30'}}))
        return dev
    return base



def _refreeze_legacy_inventory(root):
    import learning_split
    path = root / 'learning/splits/au.json'
    path.unlink()
    path.with_suffix('.sha256').unlink()
    learning_split.freeze_split(root, 'au', ['2026-06-01'], 'test', {})

def test_conversion_and_immutable_end_date(tmp_path):
    base = prepare(tmp_path); calls = []
    runner = lambda *a: calls.append(a) or {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    p = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert p['power']['inputs']['gap_pp'] == 5
    assert len(calls) == 1 and calls[0][0] == 'au' and calls[0][2:] == (5, .2) and calls[0][1] != str(base)
    assert p['dsl']['end_date'] == '2027-12-08'
    assert p['metadata']['fit_cutoff'] == '2026-12-07'
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW + timedelta(days=1), runner=runner)[0] == p


@pytest.mark.parametrize(('coverage', 'effect'), [(.5, .04), (.2, .4)])
def test_out_of_range(tmp_path, coverage, effect):
    prepare(tmp_path, coverage=coverage, effect=effect)
    p = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]
    assert p['status'] == 'power_inputs_out_of_range'


def test_exploratory_and_l3(tmp_path):
    prepare(tmp_path, exploratory=True)
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW) == []
    path = tmp_path / 'learning' / 'screens' / '2026Q3' / 'au.json'
    data = json.loads(path.read_text()); data['exploratory'] = False; path.write_text(json.dumps(data))
    (tmp_path / 'learning' / 'hypotheses.jsonl').write_text(''.join(json.dumps({'domain':'au', 'state':'watching'}) + '\n' for _ in range(10)))
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]['status'] == 'l3_full'


def register_process(root, arm, package, out):
    try:
        registry.register(arm, 'H-1', package, root=root, now=NOW, proposal=root / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
        out.put('ok')
    except Exception as e:
        out.put(str(e))


def test_competing_processes_and_retry(tmp_path):
    arm, package = setup(tmp_path)
    package = signed_package(tmp_path, package)
    other = json.loads(json.dumps(package))
    ctx = multiprocessing.get_context('spawn'); out = ctx.Queue()
    ps = [ctx.Process(target=register_process, args=(tmp_path, arm, p, out)) for p in (package, other)]
    for p in ps: p.start()
    for p in ps: p.join(30); assert p.exitcode == 0
    assert sorted([out.get(timeout=5), out.get(timeout=5)]) == ['ok', 'ok']
    slot = quota.slots(tmp_path)[0]; winner = package if slot['arm_id'] == 'arm-1' else other
    registry.register(arm, 'H-1', winner, root=tmp_path, now=NOW + timedelta(seconds=1), proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert len(quota.slots(tmp_path)) == 1
    assert registry.orphan_reservations(tmp_path) == []


def test_global_limit_and_release(tmp_path, monkeypatch):
    for i in range(4): quota.reserve(tmp_path, '2026-12', str(i), str(i), 'a' * 64, 'date')
    with pytest.raises(ValueError, match='quota_full'): quota.reserve(tmp_path, '2026-12', 'fifth', 'x', 'b' * 64, 'date')
    root = tmp_path / 'other'; arm, package = setup(root)
    monkeypatch.setattr(registry.os, 'link', lambda *a: (_ for _ in ()).throw(OSError('failed')))
    with pytest.raises(OSError): registry.register(arm, 'H-1', package, root=root, now=NOW, proposal=root / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(root) == []


def test_missing_config_and_baseline(tmp_path):
    prepare(tmp_path)
    (tmp_path / 'learning' / 'power_config.json').unlink()
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]['status'] == 'power_profile_missing'


@pytest.mark.parametrize('missing', ['split', 'dev'])
def test_missing_prerequisite_does_not_reserve_proposal(tmp_path, missing):
    import learning_split
    base = prepare(tmp_path, sealed=False)
    if missing == 'dev':
        learning_split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'test', {})
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW,
                               runner=lambda *a: pytest.fail('runner read missing dev'))[0]
    assert blocked['status'] == 'power_profile_missing'
    assert len(list((tmp_path / 'learning/proposal_blocked').glob('*.json'))) == 1
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    if missing == 'split':
        learning_split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'test', {})
    sha = learning_split.export_dev(tmp_path, 'au', base.read_bytes())
    config = tmp_path / 'learning/power_config.json'
    config.write_text(json.dumps({'au': {'base': str(tmp_path / 'learning/splits/au.dev.json'),
                                          'sha256': sha, 'window_end': '2026-06-30'}}))
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    actual = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert actual['status'] == 'power_ok'
    assert actual['arm_id'] == blocked['arm_id']
    assert (tmp_path / 'learning/proposals/2026Q3/au' / (actual['arm_id'] + '.json')).is_file()


def test_crash_reservation_recovery(tmp_path):
    arm, package = setup(tmp_path)
    class Crash(BaseException): pass
    original = registry._write_registration
    try:
        registry._write_registration = lambda *args: (_ for _ in ()).throw(Crash())
        with pytest.raises(Crash): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    finally:
        registry._write_registration = original
    assert registry.orphan_reservations(tmp_path) == []
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW + timedelta(seconds=10), proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(tmp_path)[0]['manifest_sha256'] == sha
    assert not registry.orphan_reservations(tmp_path)


def test_screen_not_due_late_and_tamper(tmp_path):
    prepare(tmp_path)
    with pytest.raises(ValueError, match='not yet due'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=datetime(2026, 10, 7, tzinfo=timezone.utc))
    p = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]})[0]
    path = tmp_path / 'learning' / 'screens' / '2026Q3' / 'au.json'
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='digest'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)
    path.write_bytes(path.read_bytes().rstrip())
    family_path = tmp_path / 'learning' / 'families' / 'au-L4-2026Q3.json'
    family = json.loads(family_path.read_text()); family['sealed_at'] = '2026-07-03T00:00:00Z'; family['sealed_late'] = True
    family['sha256'] = dsl.family_digest(family); family_path.write_text(json.dumps(family))
    with pytest.raises(ValueError, match='family'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)


@pytest.mark.parametrize('bad', ['hash', 'invalid_window'])
def test_profile_requires_verified_prequarter_artifact(tmp_path, bad):
    prepare(tmp_path)
    path = tmp_path / 'learning' / 'power_config.json'; config = json.loads(path.read_text())
    if bad == 'hash': config['au']['sha256'] = '0' * 64
    else: config['au']['window_end'] = 'invalid'
    path.write_text(json.dumps(config))
    p = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]
    assert p['status'] == 'power_profile_missing' and p['power']['error']


def test_cross_month_retry_and_identity(tmp_path):
    arm, package = setup(tmp_path)
    first = datetime(2026, 12, 31, 12, 59, tzinfo=timezone.utc)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=first, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert registry.register(arm, 'H-1', package, root=tmp_path, now=first + timedelta(minutes=2), proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json') == sha
    assert len(quota.slots(tmp_path)) == 1 and quota.slots(tmp_path)[0]['status'] == 'committed'
    other = json.loads(json.dumps(package)); other['metadata']['arm_id'] = 'other'
    candidate = json.loads((tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json').read_text()); candidate['arm_id'] = 'other'; candidate['metadata'] = other['metadata']
    candidate['proposal_sha256'] = proposer.content_digest(candidate)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'other.json'
    path.with_suffix('.devdata').write_bytes((tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.devdata').read_bytes())
    candidate['power']['dev_corpus']['path'] = str(path.with_suffix('.devdata'))
    candidate['proposal_sha256'] = proposer.content_digest(candidate); path.write_text(json.dumps(candidate))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    frozen_doc = json.loads(next((tmp_path / 'learning' / 'frozen' / 'arm-1').glob('*.json')).read_text()); frozen_doc['arm_id'] = 'other'
    other_frozen = proposer._au_registered_arm().seal_frozen(tmp_path, frozen_doc)
    candidate['power']['frozen'] = dict(candidate['power']['frozen'], sha256=other_frozen)
    other['signoff']['frozen_sha256'] = other_frozen
    other_result = tmp_path / 'learning' / 'power' / 'other' / 'result.json'
    other_result.parent.mkdir(parents=True)
    doc = json.loads((tmp_path / 'learning' / 'power' / 'arm-1' / 'result.json').read_text()); doc['arm_id'] = 'other'
    other_result.write_text(json.dumps(doc))
    candidate['power']['result_sha256'] = hashlib.sha256(other_result.read_bytes()).hexdigest()
    candidate['proposal_sha256'] = proposer.content_digest(candidate); path.write_text(json.dumps(candidate))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    other['signoff']['power_result_sha256'] = candidate['power']['result_sha256']
    other['signoff']['proposal_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    _refreeze_legacy_inventory(tmp_path)
    with pytest.raises(ValueError, match='identity'): registry.register(arm, 'H-1', other, root=tmp_path, now=first, proposal=path)


def test_missing_proposal_and_l3_recheck(tmp_path):
    arm, package = setup(tmp_path)
    with pytest.raises(TypeError): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW)
    with (tmp_path / 'learning' / 'hypotheses.jsonl').open('a') as f:
        for _ in range(10): f.write(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n')
    with pytest.raises(ValueError, match='l3_full'): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(tmp_path) == []


def test_fsync_failure_and_orphan_reconciliation(tmp_path, monkeypatch):
    arm, package = setup(tmp_path)
    monkeypatch.setattr(registry, 'fsync_dir', lambda *_: (_ for _ in ()).throw(OSError('fsync')))
    with pytest.raises(OSError, match='fsync'): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(tmp_path) == []
    quota.reserve(tmp_path, '2026-12', 'au', 'orphan', 'a' * 64, 'date')
    registry.verify(tmp_path)
    assert quota.slots(tmp_path) == []


def test_proposal_tampering_rejected(tmp_path):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='proposal digest'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)


def test_log_without_checkpoint_keeps_pending(tmp_path, monkeypatch):
    import learning_chain
    arm, package = setup(tmp_path)
    original = learning_chain.atomic_replace
    def fail_backup(path, raw):
        if path.name == 'registrations.head.bak.json': raise OSError('checkpoint')
        return original(path, raw)
    monkeypatch.setattr(learning_chain, 'atomic_replace', fail_backup)
    with pytest.raises(ValueError, match='head mismatch'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(tmp_path)[0]['status'] == 'pending'
    with pytest.raises(ValueError, match='head mismatch'): registry.verify(tmp_path)
    assert quota.slots(tmp_path)[0]['status'] == 'pending'


def test_pending_with_chain_evidence_commits(tmp_path):
    import sqlite3
    arm, package = setup(tmp_path)
    registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    with sqlite3.connect(tmp_path / 'learning' / 'registrations.sqlite') as db:
        db.execute("UPDATE slots SET status='pending'")
    registry.verify(tmp_path)
    assert quota.slots(tmp_path)[0]['status'] == 'committed'


def test_proposer_to_registry_and_missing_evidence(tmp_path):
    prepare(tmp_path)
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *args: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]})[0]
    arm = proposal['dsl']
    (tmp_path / 'learning' / 'hypotheses.jsonl').write_text(json.dumps({'id': 'H-1', 'born': '2026-12-01', 'domain': 'au', 'cohort': arm['cohort'], 'direction': arm['direction']}) + '\n')
    package = {'metadata': proposal['metadata'], 'signoff': {'provenance': {}, 'reviewer_model': 'gpt-6.2-sol', 'review_sha256': 'a'*64, 'verdict': 'SHIP', 'signed_at': '2026-12-08T01:00:00Z'}}
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / (proposal['arm_id'] + '.json')
    package['signoff'].update(proposal_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), power_result_sha256=proposal['power']['result_sha256'], signed_at=NOW.isoformat(),
                              frozen_sha256=proposal['power']['frozen']['sha256'])
    bad = dict(proposal, power={'status': 'power_ok'})
    bad['proposal_sha256'] = proposer.content_digest(bad)
    fake = tmp_path / 'fake.json'; fake.write_text(json.dumps(bad))
    fake.with_suffix('.sha256').write_text(hashlib.sha256(fake.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match='formal directory'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=fake)
    # Without the frozen SHA in the signoff the same proposal cannot register.
    unsigned = json.loads(json.dumps(package)); del unsigned['signoff']['frozen_sha256']
    with pytest.raises(ValueError, match='signoff'):
        registry.register(arm, 'H-1', unsigned, root=tmp_path, now=NOW, proposal=path)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    manifest = json.loads((tmp_path / 'learning' / 'arms' / proposal['arm_id'] / (sha + '.json')).read_bytes())
    assert manifest['power_report']['baseline'] == proposal['power']['baseline']
    assert manifest['fit_cutoff'] == '2026-12-07'
    assert manifest['power_report']['frozen']['status'] == 'sealed'


def test_screen_removed_nomination_is_rejected(tmp_path):
    prepare(tmp_path)
    proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *args: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]})
    path = tmp_path / 'learning' / 'screens' / '2026Q3' / 'au.json'
    data = json.loads(path.read_text()); data['nominations'] = []; path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='screen digest'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)


def test_runner_reads_verified_snapshot(tmp_path):
    base = prepare(tmp_path)
    def runner(domain, snapshot, gap, coverage):
        base.write_text('modified')
        assert json.loads(Path(snapshot).read_text())['races'] == [{'date': '2026-06-01', 'id': 'dev'}]
        return {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert proposal['power']['dev_corpus']['rows'] == 1


def test_registered_retry_without_inputs(tmp_path):
    arm, package = setup(tmp_path)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    (tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json').unlink()
    (tmp_path / 'learning' / 'screens' / '2026Q3' / 'au.json').unlink()
    assert registry.lookup('arm-1', root=tmp_path) == sha
    with pytest.raises((ValueError, FileNotFoundError)):
        registry.register({}, 'gone', package, root=tmp_path, now=NOW + timedelta(days=800), proposal=tmp_path / 'missing')


@pytest.mark.parametrize('missing', ['file', 'empty', 'table'])
def test_quota_rebuild(tmp_path, missing):
    import sqlite3
    arm, package = setup(tmp_path)
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    dbpath = tmp_path / 'learning' / 'registrations.sqlite'
    if missing == 'file':
        dbpath.unlink()
    else:
        with sqlite3.connect(dbpath) as db:
            db.execute('DELETE FROM slots' if missing == 'empty' else 'DROP TABLE slots')
    registry.verify(tmp_path)
    assert quota.slots(tmp_path)[0]['manifest_sha256'] == sha
    with pytest.raises(ValueError, match='quota_full'):
        quota.reserve(tmp_path, '2026-12', 'au', 'other', 'b'*64, NOW.isoformat())


def test_unregistered_orphan_uses_original_month(tmp_path, monkeypatch):
    arm, package = setup(tmp_path)
    first = datetime(2026, 12, 31, 12, 59, tzinfo=timezone.utc)
    original = registry.Chain.append
    monkeypatch.setattr(registry.Chain, 'append', lambda *a: (_ for _ in ()).throw(OSError('interrupted')))
    with pytest.raises(OSError): registry.register(arm, 'H-1', package, root=tmp_path, now=first, proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    monkeypatch.setattr(registry.Chain, 'append', original)
    registry.register(arm, 'H-1', package, root=tmp_path, now=first + timedelta(minutes=2), proposal=tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json')
    assert quota.slots(tmp_path)[0]['month'] == '2026-12'

@pytest.mark.parametrize('field', ['status', 'pass_rate', 'coverage', 'gap_pp', 'seeds', 'baseline', 'baseline.sha256', 'baseline.window_end'])
def test_each_power_field_required(tmp_path, field):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    candidate = json.loads(path.read_text())
    if field.startswith('baseline.'):
        del candidate['power']['baseline'][field.split('.')[1]]
    else:
        del candidate['power'][field]
    candidate['proposal_sha256'] = proposer.content_digest(candidate)
    path.write_text(json.dumps(candidate))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises(ValueError):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)


def test_content_digest_rejects_resealed_sidecar(tmp_path):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    candidate = json.loads(path.read_text()); candidate['power']['pass_rate'] = .99
    path.write_text(json.dumps(candidate))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match='content digest'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)

@pytest.mark.parametrize('failure', ['missing_baseline', 'one_seed', 'early_born', 'outside', 'symlink', 'bad_dev'])
def test_registry_rejects_untrusted_power_and_proposal(tmp_path, failure):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    candidate = json.loads(path.read_text())
    if failure == 'missing_baseline':
        Path(candidate['power']['baseline']['path']).unlink()
    elif failure == 'one_seed':
        candidate['power']['seeds'] = 1
    elif failure == 'early_born':
        candidate['born'] = '2026-11-29T00:00:00Z'
        candidate['metadata']['fit_cutoff'] = package['metadata']['fit_cutoff'] = '2026-11-28'
    elif failure == 'outside':
        path = tmp_path / 'outside.json'
    elif failure == 'symlink':
        path = path.parent / 'link.json'
        path.symlink_to(path.parent / 'arm-1.json')
        path.with_suffix('.sha256').symlink_to(path.parent / 'arm-1.sha256')
    elif failure == 'bad_dev':
        path.with_suffix('.devdata').write_text('{}')
    if failure != 'symlink':
        candidate['proposal_sha256'] = proposer.content_digest(candidate)
        path.write_text(json.dumps(candidate))
        path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    with pytest.raises((ValueError, OSError)):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    assert quota.slots(tmp_path) == []


def test_wrong_month_pending_is_inconsistency(tmp_path):
    import sqlite3
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    with sqlite3.connect(tmp_path / 'learning' / 'registrations.sqlite') as db:
        db.execute("DELETE FROM slots")
        db.execute("INSERT INTO slots VALUES (?, ?, ?, ?, ?, ?)", ('2027-01', 'au', 'arm-1', sha, NOW.isoformat(), 'pending'))
    with pytest.raises(ValueError, match='inconsistency'):
        registry.verify(tmp_path)
    assert [(s['month'], s['status']) for s in quota.slots(tmp_path)] == [('2027-01', 'pending')]


def test_hkjc_snapshot_filters_dates():
    raw = b'{"date":"2024-07-31","horses":[]}\n{"date":"2024-08-01","horses":[]}\n{"horses":[]}\n'
    dev, info = proposer.dev_snapshot(raw, 'hkjc', '2024-07-31')
    assert [json.loads(line)['date'] for line in dev.splitlines()] == ['2024-07-31']
    assert info == {'rows': 1, 'min_date': '2024-07-31', 'max_date': '2024-07-31'}
    with pytest.raises(ValueError, match='empty'):
        proposer.dev_snapshot(b'{"date":"2024-08-01"}\n', 'hkjc', '2024-07-31')
    with pytest.raises(ValueError, match='exceeds'):
        proposer.dev_snapshot(raw, 'hkjc', '2026-06-30')

@pytest.mark.parametrize('count', [2, 6, 7, 20, 21, 40])
def test_au_cutoff_matches_contract_split(count):
    from datetime import date
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from shared_racing.model_evaluation_decision import build_evaluation_input
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(count)]
    dates = list(reversed(dates)) + [dates[0]]
    cutoff = proposer.au_contract_dev_end(dates)
    development = [i for i, day in enumerate(dates) if day <= cutoff]
    terminal = [i for i, day in enumerate(dates) if day > cutoff]
    sample = json.dumps({'dates': dates, 'development': development, 'terminal': terminal}, sort_keys=True, separators=(',', ':')).encode()
    rows = [{} for _ in dates]
    result = build_evaluation_input(domain='au', dates=dates, baseline_rows=rows, candidate_rows=rows, leakage_audit_passed=True)
    assert result.baseline_sample_hash == hashlib.sha256(sample).hexdigest()


@pytest.mark.parametrize(('configured', 'effective', 'clamped'), [
    (None, '2026-06-05', True), ('2026-06-10', '2026-06-05', True),
    ('2026-06-05', '2026-06-05', False), ('2026-06-03', '2026-06-03', False),
])
def test_au_runner_excludes_terminal_dates(tmp_path, configured, effective, clamped):
    base = prepare(tmp_path, sealed=False)
    races = [{'date': f'2026-06-{i:02}', 'id': i} for i in range(1, 8)]
    base.write_text(json.dumps({'races': races}))
    path = tmp_path / 'learning' / 'power_config.json'
    config = json.loads(path.read_text())
    config['au']['sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
    if configured is None: del config['au']['window_end']
    else: config['au']['window_end'] = configured
    path.write_text(json.dumps(config))
    baseline = proposer.window_details(base.read_bytes(), 'au', configured)
    assert (baseline['configured_window_end'], baseline['contract_dev_end'], baseline['window_end'], baseline['window_end_clamped']) == (configured, '2026-06-05', effective, clamped)
    snapshot, _ = proposer.dev_snapshot(base.read_bytes(), 'au', effective)
    assert json.loads(snapshot)['races'] == [row for row in races if row['date'] <= effective]


def test_au_cutoff_requires_development_dates():
    with pytest.raises(ValueError, match='no development'):
        proposer.au_contract_dev_end(['2026-01-01'])


@pytest.mark.parametrize('failure', ['missing_result', 'short_result', 'early_signoff', 'wrong_proposal_sha', 'wrong_result_sha', 'forged_rate'])
def test_power_artifact_and_signoff_fail_closed(tmp_path, failure):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    result = tmp_path / 'learning' / 'power' / 'arm-1' / 'result.json'
    if failure == 'missing_result': result.unlink()
    elif failure in ('short_result', 'forged_rate'):
        report = json.loads(result.read_text())
        runs = report['runs']['runs']
        report['runs']['runs'] = runs[:99] if failure == 'short_result' else [dict(r, verdict='REJECT') for r in runs]
        result.write_text(json.dumps(report))
        result_sha = hashlib.sha256(result.read_bytes()).hexdigest()
        candidate = json.loads(path.read_text()); candidate['power']['result_sha256'] = result_sha
        candidate['proposal_sha256'] = proposer.content_digest(candidate)
        path.write_text(json.dumps(candidate)); path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
        package['signoff'].update(proposal_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), power_result_sha256=result_sha)
    elif failure == 'early_signoff': package['signoff']['signed_at'] = '2026-11-30T23:59:59Z'
    elif failure == 'wrong_proposal_sha': package['signoff']['proposal_sha256'] = 'b' * 64
    else: package['signoff']['power_result_sha256'] = 'b' * 64
    with pytest.raises(ValueError): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    assert not quota.slots(tmp_path)


def test_retry_rejects_identical_outside_copy(tmp_path):
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    copy = tmp_path / 'copy.json'; copy.write_bytes(path.read_bytes())
    copy.with_suffix('.sha256').write_bytes(path.with_suffix('.sha256').read_bytes())
    with pytest.raises(ValueError, match='formal directory'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=copy)


def test_duplicate_committed_month_rejected(tmp_path):
    import sqlite3
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    with sqlite3.connect(tmp_path / 'learning' / 'registrations.sqlite') as db:
        db.execute('INSERT INTO slots VALUES (?, ?, ?, ?, ?, ?)', ('2027-01', 'au', 'arm-1', sha, NOW.isoformat(), 'committed'))
    with pytest.raises(ValueError, match='inconsistency'): registry.verify(tmp_path)


def test_hkjc_burn_in_excluded():
    raw = b'{"date":"2019-09-01"}\n{"date":"2020-09-01"}\n'
    snapshot, info = proposer.dev_snapshot(raw, 'hkjc', '2021-01-01')
    assert [json.loads(line)['date'] for line in snapshot.splitlines()] == ['2020-09-01']
    assert info['min_date'] == '2020-09-01'


@pytest.mark.parametrize('field,value', [('gap_pp', 0.01), ('coverage', 0.3), ('dev_corpus_sha256', 'c' * 64), ('arm_id', 'other')])
def test_power_result_bound_to_runner_inputs(tmp_path, field, value):
    """Sol r6: unchanged seed runs must not back a proposal whose inputs differ."""
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    result = tmp_path / 'learning' / 'power' / 'arm-1' / 'result.json'
    doc = json.loads(result.read_text()); doc[field] = value; result.write_text(json.dumps(doc))
    result_sha = hashlib.sha256(result.read_bytes()).hexdigest()
    candidate = json.loads(path.read_text()); candidate['power']['result_sha256'] = result_sha
    candidate['proposal_sha256'] = proposer.content_digest(candidate)
    path.write_text(json.dumps(candidate)); path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    package['signoff'].update(proposal_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), power_result_sha256=result_sha)
    _refreeze_legacy_inventory(tmp_path)
    with pytest.raises(ValueError, match='not bound'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    assert quota.slots(tmp_path) == []


def test_retry_rejects_wrong_month_committed(tmp_path):
    """Sol r6: an idempotent retry must reconcile the quota before returning success."""
    import sqlite3
    arm, package = setup(tmp_path)
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / 'arm-1.json'
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    with sqlite3.connect(tmp_path / 'learning' / 'registrations.sqlite') as db:
        db.execute("DELETE FROM slots")
        db.execute("INSERT INTO slots VALUES (?, ?, ?, ?, ?, ?)", ('2027-01', 'au', 'arm-1', sha, NOW.isoformat(), 'committed'))
    with pytest.raises(ValueError, match='inconsistency'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)

@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba', 'tennis'])
def test_sealed_split_filters_before_snapshot(tmp_path, domain):
    import learning_split
    rows = [{'date': '2024-07-31', 'id': 1}, {'date': '2024-08-01', 'id': 2}]
    if domain == 'au':
        rows = [dict(r, meeting=r['date'] + '_Test') for r in rows]
    if domain == 'nba':
        rows = [dict(r, day=r['date'], state='won', settled_at='2024-08-02T00:00:00Z') for r in rows]
    elif domain == 'tennis':
        rows = [dict(r, match_date=r['date'], result_status='WON', settled_at='2024-08-02T00:00:00Z') for r in rows]
    keys = ['2024-07-31'] if domain in ('au', 'hkjc') else ['1']
    split = learning_split.freeze_split(tmp_path, domain, keys, 'test', {})
    raw = (json.dumps({'races': rows}) if domain == 'au' else ''.join(json.dumps(r) + '\n' for r in rows)).encode()
    snapshot, info = proposer.dev_snapshot(raw, domain, '2024-08-01', split=split)
    kept = json.loads(snapshot)['races'] if domain == 'au' else [json.loads(line) for line in snapshot.splitlines()]
    assert kept == rows[:1] and info['rows'] == 1


def test_au_split_does_not_remove_another_15_percent(tmp_path):
    import learning_split
    base = prepare(tmp_path, sealed=False)
    rows = [{'date': f'2026-06-{i:02}', 'meeting': f'2026-06-{i:02}_Test', 'id': i} for i in range(1, 8)]
    base.write_text(json.dumps({'races': rows}))
    config_path = tmp_path / 'learning' / 'power_config.json'
    config = json.loads(config_path.read_text())
    config['au']['sha256'] = hashlib.sha256(base.read_bytes()).hexdigest()
    config_path.write_text(json.dumps(config))
    split = learning_split.freeze_split(tmp_path, 'au', [r['date'] for r in rows[:6]], 'test', {})
    digest = learning_split.export_dev(tmp_path, 'au', base.read_bytes())
    config['au'].update(base=str(tmp_path / 'learning/splits/au.dev.json'), sha256=digest)
    config_path.write_text(json.dumps(config))
    def runner(domain, snapshot, gap, coverage):
        assert json.loads(Path(snapshot).read_text())['races'] == rows[:6]
        return {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert proposal['split'] == {'domain': 'au', 'keys_sha256': split['keys_sha256'], 'version': 1, 'manifest_sha256': split['manifest_sha256']}
    assert proposal['power']['dev_corpus']['rows'] == 6


def test_registry_rejects_changed_split(tmp_path, monkeypatch):
    import learning_split
    base = prepare(tmp_path, sealed=False)
    learning_split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'test', {})
    digest = learning_split.export_dev(tmp_path, 'au', base.read_bytes())
    config_path = tmp_path / 'learning/power_config.json'
    config = json.loads(config_path.read_text())
    config['au'].update(base=str(tmp_path / 'learning/splits/au.dev.json'), sha256=digest)
    config_path.write_text(json.dumps(config))
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *args: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]})[0]
    arm = proposal['dsl']
    (tmp_path / 'learning' / 'hypotheses.jsonl').write_text(json.dumps({'id': 'H-1', 'born': '2026-12-01', 'domain': 'au', 'cohort': arm['cohort'], 'direction': arm['direction']}) + '\n')
    path = tmp_path / 'learning' / 'proposals' / '2026Q3' / 'au' / (proposal['arm_id'] + '.json')
    package = {'metadata': proposal['metadata'], 'signoff': {'provenance': {}, 'reviewer_model': 'gpt-6.2-sol', 'review_sha256': 'a'*64, 'verdict': 'SHIP', 'signed_at': NOW.isoformat(), 'proposal_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'power_result_sha256': proposal['power']['result_sha256'], 'frozen_sha256': proposal['power']['frozen']['sha256']}}
    original = Path.read_bytes
    def guarded(path):
        if path == base:
            pytest.fail('registry opened mixed baseline')
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', guarded)
    registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)
    split_path = tmp_path / 'learning' / 'splits' / 'au.json'
    split_path.unlink()
    split_path.with_suffix('.sha256').unlink()
    learning_split.freeze_split(tmp_path, 'au', ['2026-06-01', '2026-07-01'], 'test', {})
    with pytest.raises(ValueError, match='split mismatch'):
        registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, proposal=path)


def test_split_proposer_never_reads_baseline(tmp_path, monkeypatch):
    import learning_split
    base = prepare(tmp_path, sealed=False)
    learning_split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'test', {})
    digest = learning_split.export_dev(tmp_path, 'au', base.read_bytes())
    config_path = tmp_path / 'learning/power_config.json'
    config = json.loads(config_path.read_text())
    config['au'].update(base=str(tmp_path / 'learning/splits/au.dev.json'), sha256=digest)
    config_path.write_text(json.dumps(config))
    original = Path.read_bytes
    def guarded(path):
        if path == base:
            pytest.fail('mixed baseline opened')
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', guarded)
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *args: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]})[0]
    assert proposal['power']['dev_corpus']['rows'] == 1


def test_split_missing_dev_reports_missing(tmp_path):
    import learning_split
    prepare(tmp_path, sealed=False)
    learning_split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'test', {})
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]['status'] == 'power_profile_missing'


def test_missing_split_never_reads_baseline_even_with_full_l3(tmp_path, monkeypatch):
    base = prepare(tmp_path, sealed=False)
    (tmp_path / 'learning/hypotheses.jsonl').write_text(''.join(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n' for _ in range(10)))
    original = Path.read_bytes
    def guarded(path):
        if path == base:
            pytest.fail('mixed baseline opened')
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', guarded)
    p = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]
    assert p['status'] == p['power']['status'] == 'power_profile_missing'


@pytest.mark.parametrize('full_l3', [False, True])
def test_empty_cutoff_window_is_retryable(tmp_path, full_l3):
    base = prepare(tmp_path)
    config = tmp_path / 'learning/power_config.json'
    if full_l3:
        (tmp_path / 'learning/hypotheses.jsonl').write_text(''.join(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n' for _ in range(10)))
    profile = json.loads(config.read_text())
    profile['au']['window_end'] = '2026-05-31'
    config.write_text(json.dumps(profile))
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW,
                               runner=lambda *a: pytest.fail('empty corpus reached runner'))[0]
    assert blocked['status'] == blocked['power']['status'] == 'power_profile_missing'
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    profile['au']['window_end'] = '2026-06-30'
    config.write_text(json.dumps(profile))
    if full_l3:
        (tmp_path / 'learning/hypotheses.jsonl').unlink()
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    actual = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert actual['status'] == 'power_ok' and actual['arm_id'] == blocked['arm_id']


@pytest.mark.parametrize('full_l3', [False, True])
def test_zero_eligible_races_is_retryable(tmp_path, full_l3, monkeypatch):
    prepare(tmp_path)
    if full_l3:
        (tmp_path / 'learning/hypotheses.jsonl').write_text(''.join(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n' for _ in range(10)))
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]
    assert blocked['status'] == blocked['power']['status'] == 'power_profile_missing'
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    assert list((tmp_path / 'learning/proposal_blocked').glob('*.json'))
    if full_l3:
        (tmp_path / 'learning/hypotheses.jsonl').unlink()
    monkeypatch.setattr(proposer.learning_power, 'eligible_count', lambda *a: 1)
    monkeypatch.setattr(proposer.learning_power, 'validate_calibration', lambda *a: None)
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    retried = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert retried['status'] == 'power_ok' and retried['arm_id'] == blocked['arm_id']


def test_devdata_symlink_rejected_before_read(tmp_path, monkeypatch):
    prepare(tmp_path)
    real_open = Path.read_bytes
    outside = tmp_path / 'outside'
    outside.write_text('secret')
    def guarded(path):
        if path == outside or path.is_symlink():
            pytest.fail('symlink target read')
        return real_open(path)
    t = dsl.TEMPLATES['days_ind']
    member = json.loads(json.dumps(dsl.mechanism_key('au', [t['atom']], t['direction'])))
    arm_id = 'au-' + hashlib.sha256(screen.canonical(['au', '2026Q3', member[1], member[2]]).encode()).hexdigest()[:16]
    folder = tmp_path / 'learning/proposals/2026Q3/au'
    folder.mkdir(parents=True)
    (folder / (arm_id + '.devdata')).symlink_to(outside)
    monkeypatch.setattr(Path, 'read_bytes', guarded)
    with pytest.raises(OSError, match="symlink"):
        proposer.propose("2026Q3", "au", root=tmp_path, now=NOW)


def test_power_eligibility_uses_ruler_rules():
    import learning_power
    from datetime import date, timedelta
    races = [{'date': (date(2026, 8, 5) + timedelta(days=i)).isoformat(),
              'meeting': 'm', 'race': i, 'rows': [{'pos': p} for p in (1, 2, 3, 4)]}
             for i in range(21)]
    count = lambda rows: learning_power.eligible_count('au', json.dumps({'races': rows}).encode())
    assert count(races[:20]) == 0
    assert count(races) == 1
    hkjc = [{'date': '2020-09-01', 'meeting': 'm', 'race': 1,
             'horses': [{'pos': p} for p in (1, 2, 3, 4)]},
            {'date': '2021-09-01', 'meeting': 'm', 'race': 2,
             'horses': [{'pos': p} for p in (1, 2, 3)]},
            {'date': '2021-09-02', 'meeting': 'm', 'race': 3,
             'horses': [{'pos': p} for p in (1, 2, 4, 5)]}]
    count_hk = lambda rows: learning_power.eligible_count('hkjc', ''.join(json.dumps(r) + '\n' for r in rows).encode())
    assert count_hk(hkjc[:1]) == 0
    assert count_hk(hkjc) == 1


def test_calibration_failure_does_not_reserve_proposal(tmp_path, monkeypatch):
    prepare(tmp_path)
    def fail(*args):
        raise ValueError('power calibration failed')
    monkeypatch.setattr(proposer.learning_power, 'validate_calibration', fail)
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]
    assert blocked['status'] == 'power_profile_missing'
    assert not list((tmp_path / 'learning/proposals').rglob('*.devdata'))
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    monkeypatch.setattr(proposer.learning_power, 'validate_calibration', lambda *a: None)
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    retried = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert retried['status'] == 'power_ok' and retried['arm_id'] == blocked['arm_id']


def test_power_error_retry_does_not_reserve_proposal(tmp_path):
    prepare(tmp_path)
    def fail(*args):
        raise OSError('transient failure')
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=fail)[0]
    assert blocked['status'] == 'power_error'
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    retried = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert retried['status'] == 'power_ok' and retried['arm_id'] == blocked['arm_id']


def test_power_error_retry_with_changed_cutoff(tmp_path):
    import learning_split
    base = prepare(tmp_path, sealed=False)
    base.write_text(json.dumps({'races': [
        {'date': '2026-06-01', 'meeting': '2026-06-01_Test'},
        {'date': '2026-06-15', 'meeting': '2026-06-15_Test'},
    ]}))
    learning_split.freeze_split(tmp_path, 'au', ['2026-06-01', '2026-06-15'], 'test', {})
    digest = learning_split.export_dev(tmp_path, 'au', base.read_bytes())
    config_path = tmp_path / 'learning/power_config.json'
    config = {'au': {'base': str(tmp_path / 'learning/splits/au.dev.json'),
                     'sha256': digest, 'window_end': '2026-06-01'}}
    config_path.write_text(json.dumps(config))
    def fail(*args):
        assert len(json.loads(Path(args[1]).read_text())['races']) == 1
        raise OSError('transient failure')
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=fail)[0]
    assert blocked['status'] == 'power_error'
    assert not list((tmp_path / 'learning/proposals').rglob('*.devdata'))
    assert not list((tmp_path / 'learning/proposals').rglob('.power-*'))
    config['au']['window_end'] = '2026-06-30'
    config_path.write_text(json.dumps(config))
    def success(*args):
        assert len(json.loads(Path(args[1]).read_text())['races']) == 2
        return {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    retried = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=success)[0]
    assert retried['status'] == 'power_ok' and retried['arm_id'] == blocked['arm_id']
    snapshot = Path(retried['power']['dev_corpus']['path'])
    assert len(json.loads(snapshot.read_text())['races']) == 2
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == retried['power']['dev_corpus']['sha256']


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), object()])
def test_unserializable_power_report_is_retryable(tmp_path, bad):
    prepare(tmp_path)
    def invalid(*args):
        return {'runs': [{'seed': i, 'verdict': 'PASS', 'metric': bad} for i in range(100)]}
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=invalid)[0]
    assert blocked['status'] == 'power_error'
    assert not list((tmp_path / 'learning/proposals').rglob('*.devdata'))
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    assert not list((tmp_path / 'learning/power').rglob('result.json'))
    success = lambda *args: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    retried = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=success)[0]
    assert retried['status'] == 'power_ok' and retried['arm_id'] == blocked['arm_id']


@pytest.mark.parametrize('after_link', [False, True])
def test_devdata_interrupted_publication_retries(tmp_path, monkeypatch, after_link):
    prepare(tmp_path)
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    original_link = proposer.os.link
    def interrupted(src, dst):
        if str(dst).endswith('.devdata'):
            if after_link:
                original_link(src, dst)
            raise OSError('interrupted publication')
        return original_link(src, dst)
    monkeypatch.setattr(proposer.os, 'link', interrupted)
    with pytest.raises(OSError, match='interrupted publication'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)
    snapshots = list((tmp_path / 'learning/proposals').rglob('*.devdata'))
    assert len(snapshots) == int(after_link)
    if snapshots:
        assert json.loads(snapshots[0].read_bytes())['races']
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    monkeypatch.setattr(proposer.os, 'link', original_link)
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]['status'] == 'power_ok'


@pytest.mark.parametrize('conflict_kind', ['devdata', 'result'])
def test_archive_conflict_does_not_seal_proposal_and_can_retry(tmp_path, monkeypatch, conflict_kind):
    prepare(tmp_path)
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    original_write = proposer._write_once
    def interrupted(path, obj):
        if path.name == 'result.json':
            raise OSError('interrupted before result')
        return original_write(path, obj)
    monkeypatch.setattr(proposer, '_write_once', interrupted)
    with pytest.raises(OSError, match='interrupted before result'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)
    snapshot = next((tmp_path / 'learning/proposals').rglob('*.devdata'))
    if conflict_kind == 'devdata':
        original = snapshot.read_bytes()
        snapshot.write_bytes(b'conflicting archive')
        conflict = snapshot
    else:
        conflict = tmp_path / 'learning/power' / snapshot.stem / 'result.json'
        conflict.parent.mkdir(parents=True)
        conflict.write_text('{}')
    monkeypatch.setattr(proposer, '_write_once', original_write)
    with pytest.raises(ValueError, match='conflict'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    if conflict_kind == 'devdata':
        snapshot.write_bytes(original)
    else:
        conflict.unlink()
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]['status'] == 'power_ok'


def test_relocation_failure_does_not_seal_proposal_and_can_retry(tmp_path, monkeypatch):
    prepare(tmp_path)
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS'} for i in range(100)]}
    # Exercise the real wrapper: relocation failure must not become fit_rejected.
    au = proposer._au_registered_arm()
    def interrupted(*args, **kwargs):
        raise RuntimeError('snapshot relocation did not settle')
    monkeypatch.setattr(au, 'freeze_once', interrupted)
    with pytest.raises(RuntimeError, match='relocation did not settle'):
        proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)
    assert not list((tmp_path / 'learning/proposals').rglob('*.json'))
    monkeypatch.setattr(proposer, 'freeze_au_weights', _stub_freeze)
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]['status'] == 'power_ok'


def test_hkjc_nomination_selects_domain_template_and_respects_min_quarter(tmp_path, monkeypatch):
    monkeypatch.setattr(dsl, 'read_family', lambda *a, **kw: family)
    member = json.loads(json.dumps(dsl.mechanism_key('hkjc', ['days:隔 36–89 日'], 'model_over')))
    for quarter, expected in [('2026Q4', False), ('2027Q1', True)]:
        family = {'family_id': f'hkjc-L4-{quarter}', 'members': [member]}
        folder = tmp_path / 'learning' / 'screens' / quarter
        folder.mkdir(parents=True)
        (folder / 'hkjc.json').write_text(json.dumps({'domain': 'hkjc', 'quarter': quarter, 'exploratory': False, 'presealed': True, 'family': family, 'sample': {'row_count': 1000}, 'nominations': [{'member': member, 'nomination': 'candidate', 'n': 200, 'effect': .04}]}))
        result = proposer.propose(quarter, 'hkjc', root=tmp_path, now=datetime(2027, 5, 1, tzinfo=timezone.utc))
        assert bool(result) is expected
        if expected:
            assert result[0]['dsl']['template_id'] == 'hkjc_days_ind'
            assert result[0]['dsl']['domain'] == 'hkjc'


def test_hkjc_forward_blind_requires_explicit_offset_and_no_dev(tmp_path, monkeypatch):
    monkeypatch.setattr(proposer, 'hkjc_prob_mapping', lambda *args: {
        'source': 'model_probability.v1', 'beta_win': .15, 'beta_source': 'reference_all_models',
        'calibration_sha256': 'a' * 64, 'fit_until': '2027-04-30'})
    quarter = '2027Q1'
    member = json.loads(json.dumps(dsl.mechanism_key('hkjc', ['days:隔 36–89 日'], 'model_over')))
    family = {'family_id': f'hkjc-L4-{quarter}', 'members': [member]}
    family['sha256'] = dsl.family_digest(family)
    monkeypatch.setattr(dsl, 'read_family', lambda *a, **kw: family)
    monkeypatch.setattr(proposer.learning_split, 'read_dev', lambda *a, **kw: pytest.fail('dev data read'))
    folder = tmp_path / 'learning' / 'screens' / quarter
    folder.mkdir(parents=True)
    (folder / 'hkjc.json').write_text(json.dumps({'domain': 'hkjc', 'quarter': quarter, 'exploratory': False,
        'presealed': True, 'family': family, 'nominations': [{'member': member, 'nomination': 'candidate'}]}))
    now = datetime(2027, 5, 1, tzinfo=timezone.utc)
    assert proposer.propose(quarter, 'hkjc', root=tmp_path, now=now)[0]['status'] == 'fixed_offset_required'
    proposal = proposer.propose(quarter, 'hkjc', root=tmp_path, now=now, hkjc_offsets={'hkjc_days_ind': -.1})[0]
    assert proposal['status'] == 'dev_unavailable'
    assert proposal['power']['mode'] == 'forward_blind'
    assert proposal['power']['frozen']['delta_logit'] == -.1
    assert not list(tmp_path.rglob('*.devdata'))
    import learning_signoff
    family_path = tmp_path / 'learning' / 'families' / (family['family_id'] + '.json')
    family_path.parent.mkdir(parents=True)
    family_path.write_text(json.dumps(family))
    path = tmp_path / 'learning' / 'proposals' / quarter / 'hkjc' / (proposal['arm_id'] + '.json')
    signed_proposal, data, hashes = learning_signoff.attachments(path, tmp_path)
    assert 'dev' not in data and hashes['weights'] == proposal['power']['frozen']['sha256']
    assert 'delta_logit' in learning_signoff.make_brief(signed_proposal, data, hashes)
    weights = tmp_path / 'learning' / 'frozen' / proposal['arm_id'] / (hashes['weights'] + '.json')
    original = weights.read_bytes()
    weights.write_text('{}')
    with pytest.raises(ValueError): learning_signoff.attachments(path, tmp_path)
    weights.write_bytes(original)
    with pytest.raises(ValueError):
        proposer.propose(quarter, 'hkjc', root=tmp_path, now=now, hkjc_offsets={'hkjc_days_ind': -.2})


def test_l3_full_retries_after_capacity_freed(tmp_path):
    prepare(tmp_path)
    ledger = tmp_path / 'learning/hypotheses.jsonl'
    ledger.write_text(''.join(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n' for _ in range(10)))
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]['status'] == 'l3_full'
    ledger.write_text('')
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]['status'] == 'power_ok'


def test_legacy_sealed_l3_full_is_retryable(tmp_path):
    prepare(tmp_path)
    ledger = tmp_path / 'learning/hypotheses.jsonl'
    ledger.write_text(''.join(json.dumps({'domain': 'au', 'state': 'watching'}) + '\n' for _ in range(10)))
    blocked = proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW)[0]
    path = tmp_path / 'learning/proposals/2026Q3/au' / (blocked['arm_id'] + '.json')
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(blocked))
    path.with_suffix('.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    ledger.write_text('')
    runner = lambda *a: {'runs': [{'seed': i, 'verdict': 'PASS' if i < 80 else 'REJECT'} for i in range(100)]}
    assert proposer.propose('2026Q3', 'au', root=tmp_path, now=NOW, runner=runner)[0]['status'] == 'power_ok'
