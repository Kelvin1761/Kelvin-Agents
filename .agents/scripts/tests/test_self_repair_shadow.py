import fcntl
import json
import multiprocessing
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import self_repair_shadow as shadow
import self_repair as sr

NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)


def manifest(path, state='failed', run='one', completed=NOW, slot='10:00'):
    path.write_text(json.dumps({'state': state, 'run_id': run, 'domain': 'au', 'target_date': '2026-12-09',
                                'mode': 'morning', 'scheduled_slot': slot, 'operation': 'predict',
                                'completed_at': completed.isoformat()}))


def registry(tmp):
    return {'job': ([str(tmp / '*.json')], 28)}


def outcome(tmp):
    out = [r for r in rows(tmp) if r['type'] == 'outcome']
    return out[-1]['natural_recovered'] if out else None


def rows(tmp):
    return shadow.ledger_rows(tmp / 'self_repair' / 'shadow_ledger.jsonl')


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    def check(label, now=None):
        files = list(tmp_path.glob('*.json'))
        files = [p for p in files if shadow.read_manifest(p)]
        latest = max(files, key=lambda p: p.stat().st_mtime_ns) if files else None
        return {'manifest_path': str(latest) if latest else None, 'fresh_manifest': True,
                'fresh': True, 'current_run_evidence': True}
    monkeypatch.setattr(shadow.job_freshness, 'check', check)
    return check


def worker(tmp, path):
    # Processes share the test fixture's monkeypatch under fork.
    shadow.observe(tmp, [('job', str(path))], NOW, registry(tmp))


def test_dedup_bad_manifest_and_stale_or_noncurrent(tmp_path, fresh):
    first, second = tmp_path / 'a.json', tmp_path / 'b.json'
    manifest(first)
    worker(tmp_path, first)
    worker(tmp_path, first)
    assert sum(r['type'] == 'candidate' for r in rows(tmp_path)) == 1
    manifest(second, run='two', completed=NOW - timedelta(hours=25))
    worker(tmp_path, second)
    worker(tmp_path, first)
    bad = tmp_path / 'bad.json'
    bad.write_text('{broken')
    worker(tmp_path, bad)
    assert sum(r['type'] == 'candidate' for r in rows(tmp_path)) == 1


def test_concurrent_processes(tmp_path, fresh):
    path = tmp_path / 'run.json'
    manifest(path)
    ctx = multiprocessing.get_context('fork')
    processes = [ctx.Process(target=worker, args=(tmp_path, path)) for _ in range(2)]
    for p in processes: p.start()
    for p in processes:
        p.join(10)
        assert p.exitcode == 0
    worker(tmp_path, path)  # a contending sweep is allowed to skip
    assert sum(r['type'] == 'candidate' for r in rows(tmp_path)) == 1


def test_nonblocking_busy_lock_and_repair_continues(tmp_path, monkeypatch):
    repair = sr.SelfRepair(control=tmp_path, now=NOW.timestamp(), dry_run=False)
    calls = []
    for name in ('check_release_activity', 'check_jobs', 'check_holders', 'check_disk', 'check_verifications', 'check_stale_worktrees', 'notify', '_save_state'):
        monkeypatch.setattr(repair, name, lambda name=name: calls.append(name))
    root = tmp_path / 'self_repair'
    root.mkdir()
    with (root / 'shadow_ledger.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = repair.run()
    assert 'check_holders' in calls and 'notify' in calls
    assert any('帳鎖忙' in note for note in report.notes)


def test_partial_and_bad_rows_recovered(tmp_path, fresh):
    root = tmp_path / 'self_repair'
    root.mkdir()
    ledger = root / 'shadow_ledger.jsonl'
    ledger.write_bytes(b'{invalid}\n{"truncated":')
    path = tmp_path / 'one.json'
    manifest(path)
    worker(tmp_path, path)
    assert len(rows(tmp_path)) == 1
    assert ledger.read_bytes().endswith(b'\n')
    worker(tmp_path, path)
    assert sum(r['type'] == 'candidate' for r in rows(tmp_path)) == 1


def test_outcome_deadline_success_freshness_and_slot(tmp_path, fresh, monkeypatch):
    first, later = tmp_path / 'one.json', tmp_path / 'two.json'
    manifest(first)
    worker(tmp_path, first)
    manifest(later, 'failed', 'two', NOW + timedelta(hours=1))
    shadow.observe(tmp_path, [], NOW + timedelta(hours=2), registry(tmp_path))
    assert outcome(tmp_path) is None
    manifest(later, 'success', 'two', NOW + timedelta(hours=1), '11:00')
    shadow.observe(tmp_path, [], NOW + timedelta(hours=3), registry(tmp_path))
    assert outcome(tmp_path) is None
    manifest(later, 'success', 'two', NOW + timedelta(hours=1))
    monkeypatch.setattr(shadow.job_freshness, 'check', lambda *a, **k: {'manifest_path': str(later), 'fresh': False, 'fresh_manifest': True, 'current_run_evidence': True})
    shadow.observe(tmp_path, [], NOW + timedelta(hours=4), registry(tmp_path))
    assert outcome(tmp_path) is None
    monkeypatch.setattr(shadow.job_freshness, 'check', fresh)
    shadow.observe(tmp_path, [], NOW + timedelta(hours=5), registry(tmp_path))
    assert outcome(tmp_path) is True
    assert shadow.summarize(tmp_path / 'self_repair' / 'shadow_ledger.jsonl')['groups']['class']['unknown']['natural_recovery_rate'] == 1


def test_deadline_false_and_late_success_excluded(tmp_path, fresh):
    first, later = tmp_path / 'one.json', tmp_path / 'two.json'
    manifest(first)
    worker(tmp_path, first)
    manifest(later, 'success', 'two', NOW + timedelta(hours=25))
    shadow.observe(tmp_path, [], NOW + timedelta(hours=26), registry(tmp_path))
    assert rows(tmp_path)[-1]['natural_recovered'] is False


def test_sydney_midnight(tmp_path, fresh):
    path = tmp_path / 'a.json'
    before = datetime(2026, 12, 9, 12, 59, tzinfo=timezone.utc)
    manifest(path, completed=before)
    shadow.observe(tmp_path, [('job', str(path))], before, registry(tmp_path))
    manifest(path, run='two', completed=before)
    shadow.observe(tmp_path, [('job', str(path))], before + timedelta(minutes=2), registry(tmp_path))
    assert [r['sydney_day'] for r in rows(tmp_path) if r['type'] == 'candidate'] == ['2026-12-09', '2026-12-10']


def test_expected_operation_from_registry():
    reg = {'au-wong-choi.morning': (['/tmp/runs/au/*/morning/10/attempt-*.json'], 28)}
    assert shadow.expected_operation('au-wong-choi.morning', reg) == 'predict'
    assert shadow.expected_operation('unknown', reg) is None


def test_expected_operation_reaches_classifier(tmp_path, fresh, monkeypatch):
    path = tmp_path / 'run.json'
    manifest(path)
    captured = []
    monkeypatch.setattr(shadow, 'expected_operation', lambda *a: 'predict')
    original = shadow.self_repair_classify.classify
    def classify(*a, **kw):
        captured.append(kw['expected_operation'])
        return original(*a, **kw)
    monkeypatch.setattr(shadow.self_repair_classify, 'classify', classify)
    worker(tmp_path, path)
    assert captured == ['predict']


def test_dry_run_and_shadow_exception(tmp_path, monkeypatch):
    repair = sr.SelfRepair(control=tmp_path, now=NOW.timestamp(), dry_run=True)
    monkeypatch.setattr(shadow, 'observe', lambda *a, **k: (_ for _ in ()).throw(ValueError('broken shadow')))
    repair.check_shadow()
    assert not (tmp_path / 'self_repair').exists()
    repair.dry_run = False
    repair.check_shadow()
    assert any('shadow 記錄失敗：ValueError' in note for note in repair.report.notes)


def test_classifier_proposes_slot_recovery_with_mapped_operation(tmp_path, fresh):
    path = tmp_path / 'run.json'
    path.write_text(json.dumps({'label': 'au-wong-choi.morning', 'resource': 'source', 'operation': 'predict',
        'state': 'failed', 'run_id': 'one', 'started_at': '2026-12-09T11:59:00+00:00',
        'completed_at': NOW.isoformat(), 'failed_step': {'kind': 'source', 'target': 'source', 'exception': 'TimeoutError', 'error': 'timeout'}}))
    reg = {'au-wong-choi.morning': ([str(tmp_path / 'runs/au/*/morning/10/attempt-*.json')], 28)}
    shadow.observe(tmp_path, [('au-wong-choi.morning', str(path))], NOW, reg)
    assert rows(tmp_path)[0]['candidate_action'] == 'recover_slot'
    assert rows(tmp_path)[0]['simulated_reservation'] is True


def test_simulated_daily_limit_and_cooldown(tmp_path, fresh, monkeypatch):
    monkeypatch.setattr(shadow.self_repair_classify, 'classify', lambda *a, **k: {
        'fingerprint': 'stable', 'class': 'source_timeout', 'candidate_action': 'recover_slot', 'evidence': []})
    path = tmp_path / 'run.json'
    for index, minutes in enumerate((0, 15, 30, 60)):
        at = NOW - timedelta(hours=2) + timedelta(minutes=minutes)
        manifest(path, run=str(index), completed=at)
        shadow.observe(tmp_path, [('job', str(path))], at, registry(tmp_path))
    assert [r['simulated_reservation'] for r in rows(tmp_path) if r['type'] == 'candidate'] == [True, False, True, False]


def test_sol_r2_shadow_statistics(tmp_path, fresh):
    old = tmp_path / 'old.json'
    manifest(old, completed=NOW - timedelta(hours=2))
    shadow.observe(tmp_path, [('job', str(old))], NOW, registry(tmp_path))
    assert any(r['type'] == 'candidate' for r in rows(tmp_path))          # 2h-old failure still recorded
    ok = tmp_path / 'ok.json'
    manifest(ok, 'success', 'two', NOW - timedelta(hours=1))
    newer = tmp_path / 'z.json'
    manifest(newer, 'failed', 'three', NOW - timedelta(minutes=30), '12:00')  # supersedes the success
    shadow.observe(tmp_path, [], NOW, registry(tmp_path))
    assert outcome(tmp_path) is True
    cand = {'label': 'job', 'slot': None, 'completed_at': (NOW - timedelta(hours=25)).isoformat(),
            'operation': 'predict', 'run_id': 'x'}
    assert shadow.natural_result(cand, registry(tmp_path), [], NOW) == (None, 'closed:no_slot')
    path = tmp_path / 'self_repair' / 'shadow_ledger.jsonl'
    with path.open('a') as f:
        f.write(json.dumps({'type': 'candidate', 'event_key': 'k', 'fingerprint': 'f', 'label': 'l', 'at': 'a',
                            'sydney_day': 'd', 'class': [], 'candidate_action': 'report'}) + '\n')
    shadow.summarize(path)   # malformed row skipped, no crash


def test_sol_r3_supersede_by_completion_and_missing_fields(tmp_path, fresh):
    cand = {'label': 'job', 'slot': None, 'completed_at': None, 'operation': 'predict', 'run_id': 'x',
            'at': (NOW - timedelta(hours=1)).isoformat()}
    assert shadow.natural_result(cand, registry(tmp_path), [], NOW) == (None, None)
    cand['at'] = (NOW - timedelta(hours=25)).isoformat()
    assert shadow.natural_result(cand, registry(tmp_path), [], NOW) == (None, 'closed:no_completion_time')
    first = tmp_path / 'one.json'
    manifest(first, completed=NOW - timedelta(hours=3))
    ok = tmp_path / 'ok.json'
    manifest(ok, 'success', 'two', NOW - timedelta(hours=1))
    older = tmp_path / 'zz.json'                                   # newest mtime, but completed earlier
    manifest(older, 'failed', 'zero', NOW - timedelta(hours=5), '09:00')
    base = {'label': 'job', 'slot': shadow.identity(json.loads(first.read_text())),
            'completed_at': (NOW - timedelta(hours=3)).isoformat(), 'run_id': 'one'}
    res = shadow.natural_result(base, registry(tmp_path), [first, ok, older], NOW)   # no 'operation' key: no crash
    assert res[0] is not True


def test_current_freshness_not_borrowed_by_other_success(tmp_path, monkeypatch):
    first, ok, cur = tmp_path / 'one.json', tmp_path / 'ok.json', tmp_path / 'cur.json'
    manifest(first, completed=NOW - timedelta(hours=3))
    manifest(ok, 'success', 'two', NOW - timedelta(hours=1))
    manifest(cur, 'failed', 'zero', NOW - timedelta(hours=2), '09:00')   # current, but completed before the success
    monkeypatch.setattr(shadow.job_freshness, 'check', lambda *a, **k: {'manifest_path': str(cur), 'fresh': True,
                                                                         'fresh_manifest': True, 'current_run_evidence': True})
    m = json.loads(first.read_text())
    cand = {'label': 'job', 'slot': shadow.identity(m), 'operation': shadow.operation(m),
            'completed_at': (NOW - timedelta(hours=3)).isoformat(), 'run_id': 'one'}
    assert shadow.natural_result(cand, registry(tmp_path), [first, ok, cur], NOW)[0] is not True
