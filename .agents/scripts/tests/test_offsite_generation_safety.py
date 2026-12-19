"""Small synthetic restart cases; all storage and sources are isolated fakes."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offsite_backup as ob


class MemoryBackend:
    def __init__(self):
        self.data = {}
        self.fail_shared_pointer = False
        self.fail_delete = False

    def put(self, key, path):
        if key == 'manifests/LATEST' and self.fail_shared_pointer:
            self.fail_shared_pointer = False
            raise ob.BackupError('synthetic pointer failure')
        self.data[key] = Path(path).read_bytes()

    def get(self, key, path):
        if key not in self.data:
            raise ob.BackupError('synthetic missing object')
        Path(path).write_bytes(self.data[key])

    def delete(self, key):
        if self.fail_delete:
            self.fail_delete = False
            raise ob.BackupError('synthetic cleanup failure')
        self.data.pop(key, None)

    def manifest(self, pointer='manifests/LATEST.key'):
        generation = self.data[pointer].decode().strip()
        return json.loads(self.data[f'manifests/{generation}.enc'])


@pytest.fixture
def fake_run(tmp_path, monkeypatch):
    a, b = tmp_path / 'a', tmp_path / 'b'
    a.mkdir(); b.mkdir()
    (a / 'x').write_text('synthetic A')
    (b / 'x').write_text('synthetic B1')
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    monkeypatch.setattr(ob, '_key_fingerprint', lambda _: 'key')
    monkeypatch.setattr(ob, 'KEEP_GENERATIONS', 2)
    monkeypatch.setattr(ob, '_encrypt_json', lambda manifest, key, path: path.write_text(json.dumps(manifest)))
    monkeypatch.setattr(ob, '_decrypt_json', lambda path, key: json.loads(path.read_text()))

    def pack(group, files, key, work):
        part = work / 'part.000'
        part.write_bytes(b'|'.join((Path(group['base']) / f[0]).read_bytes() for f in files))
        return [part]

    monkeypatch.setattr(ob, 'pack', pack)
    memory = {'state': {}, 'fail_commit': False}
    def write_state(state):
        previous = memory['state'].get('generations') or []
        if memory['fail_commit'] and state.get('generations', []) != previous:
            memory['fail_commit'] = False
            raise OSError('synthetic commit failure')
        memory['state'] = copy.deepcopy(state)
    monkeypatch.setattr(ob, 'read_state', lambda: copy.deepcopy(memory['state']))
    monkeypatch.setattr(ob, 'write_state', write_state)
    backend = MemoryBackend()
    cfg = {'backend': 'synthetic', 'key_file': 'synthetic'}
    def run():
        return ob._run_locked(False, cfg, backend, [('a', a), ('b', b)])
    return a, b, memory, backend, run


def group_objects(manifest, name):
    group, = [g for g in manifest['groups'] if g['name'] == name]
    return [item['key'] for item in group['objects']]


def assert_manifest_resolvable(backend, manifest):
    for group in manifest['groups']:
        for item in group['objects']:
            assert item['key'] in backend.data


@pytest.mark.parametrize('failure', ['state_commit', 'shared_pointer'])
def test_retry_after_partial_publication_cannot_regress_offline_source(fake_run, failure):
    _, b, memory, backend, run = fake_run
    run()
    (b / 'x').write_text('synthetic B2 changed')
    if failure == 'state_commit':
        memory['fail_commit'] = True
    else:
        backend.fail_shared_pointer = True
    with pytest.raises((OSError, ob.BackupError)):
        run()
    published = backend.manifest()
    newest_b = group_objects(published, 'b/x')
    assert_manifest_resolvable(backend, published)
    latest_content = [backend.data[key] for key in newest_b]
    b.rename(b.with_name('offline-b'))
    try:
        run()
    except ob.BackupError:
        # Refusal is safe only if the last published profile generation survives.
        assert backend.manifest() == published
        assert_manifest_resolvable(backend, published)
    else:
        current = backend.manifest()
        assert_manifest_resolvable(backend, current)
        assert [backend.data[key] for key in group_objects(current, 'b/x')] == latest_content


def test_restart_after_cleanup_failure_preserves_retained_shared_objects(fake_run):
    a, _, memory, backend, run = fake_run
    run()
    shared = group_objects(backend.manifest(), 'b/x')
    (a / 'x').write_text('synthetic A2 changed')
    run()
    (a / 'x').write_text('synthetic A3 changed again')
    backend.fail_delete = True
    try:
        run()
    except ob.BackupError:
        pass
    assert backend.fail_delete is False  # Ensure cleanup fault really fired.
    assert group_objects(backend.manifest(), 'b/x') == shared
    assert_manifest_resolvable(backend, backend.manifest())
    backend.fail_delete = False
    run()
    profile = memory['state']['profiles'][memory['state']['profile_id']]
    for generation in profile['generations']:
        manifest = json.loads(backend.data[f'manifests/{generation}.enc'])
        assert_manifest_resolvable(backend, manifest)
        assert group_objects(manifest, 'b/x') == shared


def _interrupted_publication(fake_run):
    a, b, memory, backend, run = fake_run
    run()
    (b / 'x').write_text('synthetic changed pending')
    backend.fail_shared_pointer = True
    with pytest.raises(ob.BackupError):
        run()
    profile = memory['state']['profiles'][memory['state']['profile_id']]
    assert 'publication' in profile
    return profile['publication']['generation']


def test_foreign_scoped_pointer_refuses_without_mutating(fake_run):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    backend.data['manifests/LATEST.key'] = b'foreign-writer\n'
    before_objects, before_state = copy.deepcopy(backend.data), copy.deepcopy(memory['state'])
    with pytest.raises(ob.BackupError): run()
    assert backend.data == before_objects and memory['state'] == before_state
    assert f'manifests/{pending}.enc' in backend.data


def test_tampered_pending_manifest_refuses_without_mutating(fake_run):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    backend.data[f'manifests/{pending}.enc'] += b'tamper'
    before_objects, before_state = copy.deepcopy(backend.data), copy.deepcopy(memory['state'])
    with pytest.raises(ob.BackupError): run()
    assert backend.data == before_objects and memory['state'] == before_state
    assert f'manifests/{pending}.enc' in backend.data


@pytest.mark.parametrize('invalid', [None, {}, {'generation': 'missing-index'}, {'index': {}}])
def test_invalid_or_incomplete_intent_refuses_without_mutating(fake_run, invalid):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    state = memory['state']
    state['profiles'][state['profile_id']]['publication'] = invalid
    before_objects, before_state = copy.deepcopy(backend.data), copy.deepcopy(state)
    with pytest.raises(ob.BackupError): run()
    assert backend.data == before_objects and memory['state'] == before_state
    assert f'manifests/{pending}.enc' in backend.data


def test_repeated_commit_failures_preserve_pending_and_recover(fake_run):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    for _ in range(2):
        memory['fail_commit'] = True
        with pytest.raises(OSError): run()
        profile = memory['state']['profiles'][memory['state']['profile_id']]
        assert profile['publication']['generation'] == pending
        assert backend.data['manifests/LATEST.key'].decode().strip() == pending
        assert_manifest_resolvable(backend, backend.manifest())
    run()
    profile = memory['state']['profiles'][memory['state']['profile_id']]
    assert 'publication' not in profile
    assert pending in profile['generations']
    assert_manifest_resolvable(backend, backend.manifest())


def test_shared_pointer_cannot_override_scoped_pending_state(fake_run):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    backend.data['manifests/LATEST'] = b'other-profile\n'
    run()
    profile = memory['state']['profiles'][memory['state']['profile_id']]
    assert pending in profile['generations']
    assert backend.data['manifests/LATEST.key'].decode().strip() == profile['generations'][-1]
    assert_manifest_resolvable(backend, backend.manifest())


def test_resume_keeps_a_drill_that_completed_after_the_interruption(fake_run):
    _, _, memory, backend, run = fake_run
    pending = _interrupted_publication(fake_run)
    profile = memory['state']['profiles'][memory['state']['profile_id']]
    report = dict(at='2026-12-20T10:00:00+00:00', ok=True, generation=pending)
    profile['last_drill'] = memory['state']['last_drill'] = report
    backend.fail_shared_pointer = False
    run()
    current = memory['state']['profiles'][memory['state']['profile_id']]
    assert current['last_drill'] == report and memory['state']['last_drill'] == report
