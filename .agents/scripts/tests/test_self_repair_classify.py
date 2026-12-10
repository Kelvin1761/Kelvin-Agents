"""E2 classification is diagnostic only and fails closed on weak evidence."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from self_repair_classify import classify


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
    assert classify('job', run(error='OSError: ENOSPC'), resource='volume-a')['class'] == 'disk_full'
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
