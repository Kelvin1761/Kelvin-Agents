"""E2 classification is diagnostic only and fails closed on weak evidence."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from self_repair_classify import classify


NOW = '2026-12-10T02:00:00Z'


def ident(label, resource, **m):
    return {'label': label, 'resource': resource, 'state': 'failed', **m}


def run(**kwargs):
    manifest = {'operation': 'daily', 'state': 'failed',
                'started_at': '2026-12-10T10:00:00+11:00',
                'completed_at': '2026-12-10T10:10:00+11:00'}
    manifest.update(kwargs)
    return manifest


def test_old_and_unattributed_logs_ignored():
    log = ('2026-12-09T10:05:00+11:00 invalid_grant\n'
           '2026-12-10T10:11:00+11:00 ENOSPC\ninvalid_grant')
    assert classify('job', run(), log)['class'] == 'unknown'
    assert classify('job', run(completed_at=None), log)['class'] == 'unknown'


def test_defer_and_publication_rejected():
    step = {'detail': '下一次排程會接住做', 'reasons': ['odds_missing']}
    assert classify('job', run(state='partial', operations=[{'detail': {'steps': [step]}}]))['class'] == 'benign'
    step['reasons'] = ['publication_rejected']
    assert classify('job', run(state='partial', operations=[{'detail': {'steps': [step]}}]))['class'] == 'data_gap'


def test_defer_does_not_hide_error():
    step = {'detail': '下一次排程會接住做'}
    result = classify('job', run(state='partial', error='ValueError: bad data',
                                 operations=[{'detail': {'steps': [step]}}]))
    assert result['class'] == 'code_error'


def test_auth_before_timeout_and_adapter_not_source():
    step = {'kind': 'source', 'error': 'timed out'}
    assert classify('job', run(failed_step=step, error='invalid_grant'))['class'] == 'auth'
    assert classify('job', run(failed_step={'kind': 'adapter', 'error': 'timeout'}))['class'] == 'unknown'
    assert classify('job', run(failed_step=step), resource='source-a')['class'] == 'source_timeout'
    assert classify('job', run(operation='deploy', exit_code=77))['class'] == 'auth'


def test_disk_and_lock_evidence():
    assert classify('job', run(error='OSError: ENOSPC'), resource='/volume-a', disk={'volume': '/volume-a'})['class'] == 'disk_full'
    lock = {'holder_expired': True, 'pid_alive': False, 'original_inode_locked': True, 'flock_held': False}
    assert classify('job', run(), resource='lock-a', lock=lock)['class'] == 'lock_stale'
    assert classify('job', run(), resource='lock-a', lock={**lock, 'flock_held': True})['class'] == 'lock_busy'
    assert classify('job', run(), resource='lock-a', lock={**lock, 'original_inode_locked': False})['class'] == 'unknown'


def test_weak_status_and_missing_identity_never_propose_repair():
    for state in ('partial', 'blocked'):
        assert classify('job', run(state=state, exit_code=75))['allowed_action'] == 'report'
    result = classify('job', run(failed_step={'kind': 'source', 'error': '429'}))
    assert result['class'] == 'source_timeout' and result['allowed_action'] == 'report'
    assert result['fingerprint'] == classify('job', run(failed_step={'kind': 'source', 'error': '429'}))['fingerprint']


def test_structured_auth_overrides_deploy_timeout():
    result = classify('au', run(cloudflare_deployment={'error_class': 'auth'},
                                failed_step={'kind': 'deploy', 'error': 'timed out'}), resource='site')
    assert result['class'] == 'auth' and result['allowed_action'] == 'report'
    assert classify('au', run(cloudflare_deployment={'exit_code': 77},
                              failed_step={'kind': 'deploy', 'http_status': 503}), resource='site')['class'] == 'auth'


def test_only_error_fields_and_http_status_count():
    assert classify('job', run(failed_step={'kind': 'source', 'horse_count': 503}), resource='source')['class'] == 'unknown'
    assert classify('job', run(failed_step={'kind': 'source', 'error': 'horse_count=503'}), resource='source')['class'] == 'unknown'
    assert classify('job', run(failed_step={'kind': 'source', 'http_status': 503}), resource='source')['class'] == 'source_timeout'


def test_disk_volume_binding():
    disk = {'volume': '/volume-b', 'free_bytes': 1, 'observed_at': '2026-12-10T01:00:00Z'}
    mismatch = classify('job', run(), resource='/volume-a', disk=disk, now='2026-12-10T01:05:00Z')
    matched = classify('job', run(label='job', resource='/volume-b'), resource='/volume-b', disk=disk, now='2026-12-10T01:05:00Z', expected_operation='daily')
    assert mismatch['class'] == 'disk_full' and mismatch['allowed_action'] == 'report'
    assert '/volume-b' in mismatch['evidence'][0]
    assert matched['candidate_action'] == 'clean_temp' and mismatch['class'] == matched['class']
    assert classify('job', run(error='ENOSPC'), resource='/volume-a')['allowed_action'] == 'report'


def test_unattributed_exception_timeout():
    for error in ('TimeoutError: deadline', 'requests.exceptions.ReadTimeout: timed out'):
        assert classify('job', run(error=error))['class'] == 'unknown'
    assert classify('job', run(error='ValueError: bad data'))['class'] == 'code_error'


def test_sol_r2_regressions():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    # ENOSPC elsewhere while the measured volume has room: never clean
    out = c.classify('au', {**base, 'error': 'OSError: [Errno 28] No space left on device'}, resource='/Volumes/B',
                     disk={'volume': '/Volumes/B', 'free_bytes': 100 * 1024**3})
    assert out['allowed_action'] == 'report'
    # HTTP 401 wins over "timed out"
    out = c.classify('au', {**base, 'failed_step': {'kind': 'deploy', 'http_status': 401, 'error': 'request timed out'}}, resource='x')
    assert out['class'] == 'auth' and out['allowed_action'] == 'report'
    # succeeded run with stale step 503: nothing to do
    out = c.classify('au', {**base, 'status': 'success', 'failed_step': {'kind': 'deploy', 'http_status': 503}}, resource='x')
    assert out['allowed_action'] == 'wait'


def test_sol_r3_regressions():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    out = c.classify('au', {**base, 'error': 'No space left on device'}, resource='',
                     disk={'volume': '/Volumes/B', 'free_bytes': 1024})
    assert out['allowed_action'] == 'report'
    out = c.classify('au', {**base, 'state': 'finished', 'status': 'success',
                            'failed_step': {'kind': 'deploy', 'http_status': 503}}, resource='x')
    assert out['allowed_action'] == 'wait'
    for m in ({**base, 'failed_step': {'kind': 'deploy', 'http_status': '403', 'error': 'timed out'}},
              {**base, 'error': 'HTTP 403 forbidden', 'failed_step': {'kind': 'deploy', 'error': 'timed out'}}):
        out = c.classify('au', m, resource='x')
        assert out['class'] == 'auth' and out['allowed_action'] == 'report'


def test_sol_r4_regressions():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    for err in ('HTTP/1.1 403 Forbidden', '403 Client Error: Forbidden for url', 'ValueError: bad account id'):
        out = c.classify('au', {**base, 'error': err, 'failed_step': {'kind': 'deploy', 'error': 'request timed out'}}, resource='x')
        assert out['allowed_action'] == 'report', (err, out)
    out = c.classify('au', {**base, **ident('au', 'x'), 'failed_step': {'kind': 'deploy', 'target': 'x', 'exception': 'requests.exceptions.ReadTimeout',
                                                   'error': 'request timed out'}}, resource='x', now=NOW, expected_operation='deploy')
    assert out['candidate_action'] == 'retry_deployment'


def test_sol_r5_regressions():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    cases = [{'failed_step': {'kind': 'deploy', 'http_status': 404, 'error': 'timed out'}},
             {'failed_step': {'kind': 'deploy', 'error': 'HTTP 409 then timed out'}},
             {'error': 'ValueError: bad id\nrequests.exceptions.ReadTimeout: timed out',
              'failed_step': {'kind': 'deploy', 'error': 'timed out'}}]
    for m in cases:
        assert c.classify('au', {**base, **m}, resource='x')['allowed_action'] == 'report', m
    ok = c.classify('au', {**base, **ident('au', 'x'), 'failed_step': {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'exception': 'requests.exceptions.ReadTimeout', 'error': 'timed out'}}, resource='x', now=NOW, expected_operation='deploy')
    assert ok['candidate_action'] == 'retry_deployment'


def test_sol_r6_regressions():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    for err in ('HTTP status code: 409 then timeout', '{"status":409} timeout', 'timeout_helpers.ValueError: x timeout'):
        out = c.classify('au', {**base, 'failed_step': {'kind': 'deploy', 'error': err}}, resource='x')
        assert out['allowed_action'] == 'report', (err, out)


def test_sol_r7_actions_need_structured_fresh_evidence():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z'}
    step = {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'error': 'timed out'}
    good = c.classify('au', {**base, **ident('au', 'x'), 'failed_step': step}, resource='x', now=NOW, expected_operation='deploy')
    assert good['candidate_action'] == 'retry_deployment'
    bad = [
        ({**base, 'failed_step': {**step, 'http_status': '409.0'}}, 'x'),               # odd status format
        ({**base, 'failed_step': {**step, 'http_status': 501}}, 'x'),                   # 501 not transient
        ({**base, 'failed_step': step, 'error': 'Invalid credentials'}, 'x'),
        ({**base, 'failed_step': step, 'error': 'KeyboardInterrupt'}, 'x'),
        ({**base, 'failed_step': step, 'error': 'Exception: config timeout disabled'}, 'x'),
        ({**base, 'failed_step': step, 'cloudflare_deployment': {'status': 'verified'}}, 'x'),
        ({'operation': 'deploy', 'failed_step': step}, 'x'),                             # no time window
        ({**base, 'failed_step': step}, ''),                                             # blank identity
        ({**base, 'failed_step': step, 'resource': 'y'}, 'x'),                           # mismatched identity
    ]
    for manifest, resource in bad:
        assert c.classify('au', manifest, resource=resource)['allowed_action'] == 'report', manifest
    now = '2026-12-10T01:05:00Z'
    for disk in ({'volume': '/v', 'free_bytes': -1, 'observed_at': '2026-12-10T01:00:00Z'},
                 {'volume': '/v', 'free_bytes': 1, 'observed_at': '2026-12-09T01:00:00Z'},
                 {'volume': '/v', 'free_bytes': 1}):
        assert c.classify('au', base, resource='/v', disk=disk, now=now, expected_operation='deploy')['allowed_action'] == 'report', disk
    lock = {'holder_expired': True, 'pid_alive': False, 'original_inode_locked': True, 'flock_held': False}
    assert c.classify('au', base, resource='/l', lock=lock, now=now, expected_operation='deploy')['allowed_action'] == 'report'
    lock_ok = {**lock, 'target': '/l', 'inode': 5, 'original_inode': 5, 'observed_at': '2026-12-10T01:04:00Z'}
    lock_ok.update(device=1, original_device=1)
    assert c.classify('au', {**base, **ident('au', '/l')}, resource='/l', lock=lock_ok, now=now, expected_operation='deploy')['candidate_action'] == 'archive_holder'


def test_sol_r8_gate_vetoes():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z',
            'label': 'au', 'resource': 'x', 'state': 'failed'}
    step = {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'error': 'timed out'}
    ok = {**base, 'failed_step': step}
    assert c.classify('au', ok, resource='x', now=NOW, expected_operation='deploy')['candidate_action'] == 'retry_deployment'
    bad = [{**ok, 'label': None}, {**ok, 'operation': ' '}, {**ok, 'failed_step': {**step, 'target': 'y'}},
           {**ok, 'state': 'ready'}, {**ok, 'state': 'failed', 'status': 'complete'},
           {**ok, 'completed_at': '2027-01-01T00:00:00Z'}, {**ok, 'verified': {'ok': True}},
           {**ok, 'result': {'no-change': 1}}, {**ok, 'detail': {'error': 'StopIteration'}},
           {**ok, 'detail': 'auth failed'}, {**ok, 'exit_code': '77'}, {**ok, 'detail': 'HTTP 501'}]
    for m in bad:
        assert c.classify('au', m, resource='x', now=NOW, expected_operation='deploy')['allowed_action'] == 'report', m
    log = '2026-12-10T00:30:00Z start\n  continuation line'
    assert c.classify('au', ok, log, resource='x', now=NOW, expected_operation='deploy')['allowed_action'] == 'report'
    now = '2026-12-10T01:05:00Z'
    lock = {'holder_expired': True, 'pid_alive': False, 'original_inode_locked': True, 'flock_held': False,
            'target': 'x', 'observed_at': '2026-12-10T01:04:00Z', 'device': 1, 'original_device': 1}
    for inode in (True, 1.0, 0, -1):
        assert c.classify('au', base, resource='x', lock={**lock, 'inode': inode, 'original_inode': inode}, now=now, expected_operation='deploy')['allowed_action'] == 'report'
    assert c.classify('au', base, resource='x', lock={**lock, 'inode': 5, 'original_inode': 5, 'original_device': 2}, now=now, expected_operation='deploy')['allowed_action'] == 'report'


def test_sol_r9_fail_closed():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z',
            'label': 'au', 'resource': 'x', 'state': 'failed'}
    step = {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'error': 'timed out'}
    ok = {**base, 'failed_step': step}
    kw = dict(resource='x', now=NOW, expected_operation='deploy')
    assert c.classify('au', ok, **kw)['candidate_action'] == 'retry_deployment'
    bad = [{**ok, 'extra': {'success': 1}}, {**ok, 'failed_step': {**step, 'error': 'HTTP/2 501 timed out'}},
           {**ok, 'failed_step': {**step, 'http_status': 503.0}}, {**ok, 'failed_step': {**step, 'detail': 'x'}},
           {**ok, 'failed_step': {**step, 'error': 'invalid_grant timed out'}},
           {**ok, 'failed_step': {**step, 'exception': 'socket.gaierror'}},
           {**ok, 'completed_at': '2026-12-09T00:00:00Z', 'started_at': '2026-12-08T23:00:00Z'},   # stale failure
           {**ok, 'nested': {'target': 'y'}}]
    for m in bad:
        assert c.classify('au', m, **kw)['allowed_action'] == 'report', m
    assert c.classify('au', ok, '2026-12-10T00:30:00Z exit_code:77', **kw)['allowed_action'] == 'report'
    assert c.classify('au', ok, resource='x', now=NOW)['allowed_action'] == 'report'            # no caller operation
    assert c.classify('au', {**ok, 'resource': 1}, resource=1, now=NOW, expected_operation='deploy')['allowed_action'] == 'report'
    lock = {'target': 'x', 'observed_at': '2026-12-10T01:59:00Z', 'inode': 5, 'device': 1, 'original_device': 1}
    for orig in (5.0, True):
        assert c.classify('au', base, resource='x', lock={**lock, 'original_inode': orig, 'holder_expired': True,
                          'pid_alive': False, 'original_inode_locked': True, 'flock_held': False}, **{k: v for k, v in kw.items() if k != 'resource'})['allowed_action'] == 'report'


def test_sol_r10_more_fail_closed():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z',
            'label': 'au', 'resource': 'x', 'state': 'failed'}
    step = {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'error': 'timed out'}
    ok = {**base, 'failed_step': step}
    kw = dict(resource='x', now=NOW, expected_operation='deploy')
    bad = [{**ok, 'failed_step': {**step, 'target': ['y']}}, {**ok, 'meta': {'target': {'a': 1}}},
           {**ok, 'failed_step': {**step, 'kind': 'source'}}, {**ok, 'failed_step': {k: v for k, v in step.items() if k != 'target'}},
           {**ok, 'run_id': 'denied: auth'}, {**ok, 'slot': 'x y'},
           {**ok, 'failed_step': {**step, 'error': 'timed out\nPermissionError'}},
           {**ok, 'failed_step': {**step, 'error': 'source timed out x'}},
           {**ok, 'failed_step': {**step, 'exception': 'ReadTimeout'}},
           {**ok, 'started_at': '2026-12-10 00:00:00'},
           {**ok, 'failed_step': {**step, 'kind': {'a': 1}}}, {**ok, 'failed_step': {**step, 'exception': ['x']}}]
    for m in bad:
        assert c.classify('au', m, **kw)['allowed_action'] == 'report', m
    assert c.classify('au', ok, None, **kw)['allowed_action'] == 'report'
    now = '2026-12-10T01:05:00Z'
    disk = {'volume': 'x', 'free_bytes': 1, 'observed_at': '2026-12-10T01:00:00Z'}
    out = c.classify('au', {**base, 'state': 'success'}, resource='x', disk=disk, now=now, expected_operation='deploy')
    assert out['candidate_action'] == 'clean_temp'                                   # env fact, independent of run state
    assert c.classify('au', base, resource='x', disk={**disk, 'target': 'y'}, now=now, expected_operation='deploy')['allowed_action'] == 'report'


def test_pr1_never_authorises_and_never_raises():
    import self_repair_classify as c
    base = {'operation': 'deploy', 'started_at': '2026-12-10T00:00:00Z', 'completed_at': '2026-12-10T01:00:00Z',
            'label': 'au', 'resource': 'x', 'state': 'failed',
            'failed_step': {'kind': 'deploy', 'target': 'x', 'http_status': 503, 'error': 'timed out'}}
    out = c.classify('au', base, resource='x', now=NOW, expected_operation='deploy')
    assert out['candidate_action'] == 'retry_deployment' and out['allowed_action'] == 'report'
    loop = {}; loop['self'] = loop
    for weird in ({'failed_step': loop}, {'operations': 5}, {'reasons': {'a': object()}}, {'label': '\ud800'}):
        r = c.classify('au', {**base, **weird}, resource='x', now=NOW, expected_operation='deploy')
        assert r['allowed_action'] in ('report', 'wait')


def test_non_mapping_observation_is_unknown():
    import self_repair_classify as c
    r = c.classify('x', {'state': 'success'}, lock=42)
    assert (r['class'], r['allowed_action']) == ('unknown', 'report')
