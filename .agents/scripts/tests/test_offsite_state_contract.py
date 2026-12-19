"""State damage must stop a run before it creates a new remote generation."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offsite_backup as ob


def synthetic():
    key = 'objects/data/001.000'
    profile = {'backend': 'fake', 'generations': ['001'], 'gen_objects': {'001': [key]},
               'all_objects': [key], 'last_manifest_groups': [{'objects': [{'key': key}]}],
               'last_success': '2026-12-12T18:00:00+00:00', 'pending': {}}
    name = '["fake","key"]'
    return {**copy.deepcopy(profile), 'profiles': {name: profile}, 'profile_id': name}


@pytest.fixture
def state(monkeypatch, tmp_path):
    path = tmp_path / 'state.json'
    monkeypatch.setattr(ob, 'STATE', path)
    monkeypatch.setattr(ob, 'CONFIG', tmp_path / 'configured.json')
    ob.CONFIG.write_text('{}')
    monkeypatch.setattr(ob, 'load_config', lambda: {'backend': 'fake', 'key_file': 'unused'})
    monkeypatch.setattr(ob, '_key_fingerprint', lambda _: 'key')
    return path


def test_first_run_distinct_from_invalid_existing_file(state):
    assert ob.read_state() == {}
    assert not ob.status()['fresh']
    state.symlink_to(state.with_name('missing'))
    with pytest.raises(ob.BackupError):
        ob.read_state()
    assert ob.status()['state_valid'] is False


@pytest.mark.parametrize('raw', [b'', b'{', b'[]', b'null', b'{}', b'{"wrong":true}',
                                 b'{"pending":{"x":1},"pending":{}}', b'{"last_drill":NaN}',
                                 b'{"profiles":{},"profile_id":"missing"}', b'\xff'])
def test_invalid_state_cannot_become_a_new_backup(state, raw):
    state.write_bytes(raw)
    with pytest.raises(ob.BackupError):
        ob._run_locked(False, {}, object(), [])
    assert state.read_bytes() == raw
    assert ob.status()['state_valid'] is False and ob.status()['fresh'] is False


def test_non_regular_or_inaccessible_state_is_not_empty(state, monkeypatch):
    state.mkdir()
    with pytest.raises(ob.BackupError):
        ob.read_state()
    def denied(*args, **kwargs):
        raise PermissionError('synthetic private error')
    monkeypatch.setattr(ob.os, 'open', denied)
    with pytest.raises(ob.BackupError) as exc:
        ob.read_state()
    assert 'private' not in str(exc.value)


@pytest.mark.parametrize('damage', ['mirror', 'history', 'objects', 'manifest', 'intent', 'extra', 'no_reference'])
def test_missing_references_block_retirement(state, damage):
    x = synthetic()
    p = x['profiles'][x['profile_id']]
    if damage == 'mirror':
        x['pending'] = {'other': {}}
    elif damage == 'history':
        p['generations'].append('unlisted')
    elif damage == 'objects':
        p['all_objects'].clear()
    elif damage == 'manifest':
        p['last_manifest_groups'].clear()
    elif damage == 'extra':
        x['profiles']['extra'] = []
    elif damage == 'intent':
        p['publication'] = {'generation': '002', 'index': copy.deepcopy(p)}
    elif damage == 'no_reference':
        p['gen_objects'].clear()
    if damage != 'mirror':
        x.update(p)
    raw = json.dumps(x)
    state.write_text(raw)
    with pytest.raises(ob.BackupError):
        ob._run_locked(False, {}, object(), [])
    assert state.read_text() == raw


def test_last_success_must_be_aware_and_in_the_past(state):
    x = synthetic()
    state.write_text(json.dumps(x))
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    assert ob.status(now)['fresh'] is True
    for stamp in ('2026-12-14T18:00:00+00:00', '2026-12-12T18:00:00', 'not-a-time'):
        x['profiles'][x['profile_id']]['last_success'] = x['last_success'] = stamp
        state.write_text(json.dumps(x))
        assert ob.status(now)['fresh'] is False
        assert ob.status(now)['state_valid'] is False


@pytest.mark.parametrize('case,failed', [('fresh',0), ('old',1), ('invalid',1), ('down',1), ('missing',0),
                                           ('failed',1), ('pending',1), ('broken',1), ('running',0)])
def test_health_gates_backup_status(tmp_path, case, failed):
    text = (Path(__file__).resolve().parents[3] / '健康.sh').read_text()
    block = text.split('hdr "異地加密備份"',1)[1].split('# ──',1)[0]
    stub = tmp_path / 'cli'
    status = dict(configured=case!='missing', backend='fake', fresh=case!='old',
                  last_attempt_state={'broken':'invalid','running':'running','failed':'failed'}.get(case),
                  publication_pending=case=='pending',
                  state_valid=case!='invalid', last_success=None, generations=2)
    stub.write_text('#!/bin/bash\nif [ "$1" = "-" ]; then exec "$PYCMD" "$@"; fi\n'
                    + ('exit 3\n' if case=='down' else "echo '"+json.dumps(status)+"'\n"))
    stub.chmod(0o700)
    check = 'n=0\nnote_bad(){ n=$((n+1)); }\n' + block + '\nexit "$n"\n'
    got = subprocess.run(['bash','-c',check],cwd=tmp_path, timeout=10, capture_output=True,
                         env={'PATH':os.defpath, 'PY':str(stub), 'PYCMD':sys.executable})
    assert got.returncode == failed and not got.stderr
