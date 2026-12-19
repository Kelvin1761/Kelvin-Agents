"""Synthetic publication/retention failures: never use a real backup backend."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offsite_backup as ob


class FakeBackend:
    def __init__(self, *, fail_put=None, fail_delete_number=None):
        self.objects = {'manifests/old.enc': b'old manifest',
                        'objects/data/a/old.000': b'old object',
                        'manifests/LATEST.key': b'old\n',
                        'manifests/LATEST': b'old\n'}
        self.fail_put = fail_put
        self.fail_delete_number = fail_delete_number
        self.deletes = []

    def put(self, key, path):
        if self.fail_put and self.fail_put(key):
            raise ob.BackupError('synthetic publish failure')
        self.objects[key] = Path(path).read_bytes()

    def delete(self, key):
        self.deletes.append(key)
        if len(self.deletes) == self.fail_delete_number:
            raise ob.BackupError('synthetic cleanup failure')
        self.objects.pop(key, None)


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    src = tmp_path / 'source'
    src.mkdir()
    (src / 'a').write_text('new synthetic contents')
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    monkeypatch.setattr(ob, '_key_fingerprint', lambda key: 'key')
    monkeypatch.setattr(ob, 'KEEP_GENERATIONS', 1)

    def fake_pack(group, files, key_file, workdir):
        part = workdir / 'part.000'
        part.write_bytes(b'new synthetic object')
        return [part]

    def fake_manifest(manifest, key_file, path):
        path.write_bytes(json.dumps(manifest).encode())

    monkeypatch.setattr(ob, 'pack', fake_pack)
    monkeypatch.setattr(ob, '_encrypt_json', fake_manifest)
    identity = json.dumps(['fake', 'key'], separators=(',', ':'))
    prior = {'generations': ['old'],
             'last_manifest_groups': [{'name': 'data/a', 'fingerprint': 'old-fingerprint',
                                       'objects': [{'key': 'objects/data/a/old.000', 'sha256': 'x', 'bytes': 10}]}],
             'gen_objects': {'old': ['objects/data/a/old.000']},
             'all_objects': ['objects/data/a/old.000']}
    storage = {'state': {'profile_id': identity, 'profiles': {identity: prior}}, 'fail_final': False}
    monkeypatch.setattr(ob, 'read_state', lambda: copy.deepcopy(storage['state']))

    def write_state(state):
        if storage['fail_final'] and state.get('generations') != ['old']:
            raise OSError('synthetic state failure')
        storage['state'] = copy.deepcopy(state)

    monkeypatch.setattr(ob, 'write_state', write_state)
    return src, storage


def run(src, backend):
    return ob._run_locked(False, {'backend': 'fake', 'key_file': 'fake'}, backend, [('data', src)])


def assert_old_objects_exist(backend):
    assert backend.objects['manifests/old.enc'] == b'old manifest'
    assert backend.objects['objects/data/a/old.000'] == b'old object'


@pytest.mark.parametrize('failure', ['manifest', 'profile_pointer', 'shared_pointer'])
def test_failed_publication_preserves_previous_generation(isolated, failure):
    src, _ = isolated
    def fail(key):
        return ((failure == 'manifest' and key.startswith('manifests/') and key.endswith('.enc'))
                or (failure == 'profile_pointer' and key == 'manifests/LATEST.key')
                or (failure == 'shared_pointer' and key == 'manifests/LATEST'))
    backend = FakeBackend(fail_put=fail)
    with pytest.raises(ob.BackupError):
        run(src, backend)
    assert backend.deletes == []
    assert_old_objects_exist(backend)


def test_state_write_failure_after_pointers_keeps_old_generation(isolated):
    src, storage = isolated
    storage['fail_final'] = True
    backend = FakeBackend()
    with pytest.raises(OSError, match='state failure'):
        run(src, backend)
    assert backend.objects['manifests/LATEST.key'] != b'old\n'
    assert backend.objects['manifests/LATEST'] != b'old\n'
    assert backend.objects['manifests/LATEST.key'] == backend.objects['manifests/LATEST']
    assert backend.deletes == []
    assert_old_objects_exist(backend)


def test_cleanup_failure_leaves_all_persisted_state_references_present(isolated):
    src, storage = isolated
    backend = FakeBackend(fail_delete_number=2)
    try:
        run(src, backend)
    except ob.BackupError:
        pass  # Both an explicit failure and recorded deferred cleanup are valid.
    assert len(backend.deletes) >= 2
    state = storage['state']
    profile = state['profiles'][state['profile_id']]
    for generation in profile['generations']:
        assert f'manifests/{generation}.enc' in backend.objects
    for object_keys in profile['gen_objects'].values():
        assert all(key in backend.objects for key in object_keys)
    assert all(key in backend.objects for key in profile.get('all_objects', []))
    for group in profile.get('last_manifest_groups', []):
        assert all(item['key'] in backend.objects for item in group['objects'])
    for pending in profile.get('pending', {}).values():
        assert all(item['key'] in backend.objects for item in pending['objects'])
    backend.fail_delete_number = None
    run(src, backend)
    assert 'objects/data/a/old.000' not in backend.objects


def test_first_generation_with_missing_required_source_cannot_publish(tmp_path, monkeypatch):
    source = tmp_path / 'existing'
    source.mkdir()
    (source / 'a').write_text('synthetic')
    missing = tmp_path / 'missing'
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    monkeypatch.setattr(ob, '_key_fingerprint', lambda key: 'key')
    monkeypatch.setattr(ob, 'read_state', lambda: {})
    monkeypatch.setattr(ob, 'write_state', lambda state: None)
    def fake_pack(group, files, key, workdir):
        part = workdir / 'part.000'
        part.write_bytes(b'synthetic')
        return [part]
    monkeypatch.setattr(ob, 'pack', fake_pack)
    monkeypatch.setattr(ob, '_encrypt_json', lambda manifest, key, path: path.write_bytes(b'synthetic'))
    backend = FakeBackend()
    backend.objects.clear()
    with pytest.raises(ob.BackupError):
        ob._run_locked(False, {'backend': 'fake', 'key_file': 'fake'}, backend,
                       [('data', source), ('missing', missing)])
    assert not any(k.startswith('manifests/LATEST') for k in backend.objects)
    assert not backend.deletes
