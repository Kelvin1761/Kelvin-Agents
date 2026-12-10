import json
import multiprocessing
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import self_repair_shadow as shadow
import self_repair as sr


def manifest(path, state='failed', run='one', completed='2026-12-09T12:00:00+00:00', slot='10:00'):
    path.write_text(json.dumps({'state': state, 'run_id': run, 'domain': 'au', 'target_date': '2026-12-09',
                                'mode': 'morning', 'scheduled_slot': slot, 'operation': 'card', 'completed_at': completed}))


def rows(tmp):
    return shadow.ledger_rows(tmp / 'self_repair' / 'shadow_ledger.jsonl')


def worker(tmp, path):
    shadow.observe(tmp, [('job', path)], datetime(2026, 12, 9, 12, tzinfo=timezone.utc), {})


def test_dedup_and_bad_manifest(tmp_path):
    path = tmp_path / 'run.json'
    manifest(path)
    bad = tmp_path / 'bad.json'
    bad.write_text('{broken')
    worker(tmp_path, path)
    shadow.observe(tmp_path, [('job', path), ('bad', bad)], registry={})
    assert [r['type'] for r in rows(tmp_path)] == ['candidate', 'outcome']
    assert rows(tmp_path)[1]['natural_recovered'] is None


def test_concurrent_processes(tmp_path):
    path = tmp_path / 'run.json'
    manifest(path)
    processes = [multiprocessing.Process(target=worker, args=(tmp_path, path)) for _ in range(2)]
    for p in processes:
        p.start()
    for p in processes:
        p.join(10)
        assert p.exitcode == 0
    assert sum(r['type'] == 'candidate' for r in rows(tmp_path)) == 1


def test_outcome_same_slot_and_summary(tmp_path):
    first = tmp_path / 'one.json'
    second = tmp_path / 'two.json'
    manifest(first)
    registry = {'job': ([str(tmp_path / '*.json')], 24)}
    worker(tmp_path, first)
    manifest(second, 'success', 'two', '2026-12-09T13:00:00+00:00', '11:00')
    shadow.observe(tmp_path, [], registry=registry)
    assert rows(tmp_path)[-1]['natural_recovered'] is None
    manifest(second, 'success', 'two', '2026-12-09T13:00:00+00:00')
    shadow.observe(tmp_path, [], registry=registry)
    assert rows(tmp_path)[-1]['natural_recovered'] is True
    assert rows(tmp_path)[-1]['evidence_path'] == str(second)
    assert shadow.summarize(tmp_path / 'self_repair' / 'shadow_ledger.jsonl')['groups']['class']['unknown']['natural_recovery_rate'] == 1


def test_sydney_midnight(tmp_path):
    first, second = tmp_path / 'a.json', tmp_path / 'b.json'
    manifest(first)
    manifest(second, run='two')
    shadow.observe(tmp_path, [('job', first)], datetime(2026, 12, 9, 12, 59, tzinfo=timezone.utc), {})
    shadow.observe(tmp_path, [('job', second)], datetime(2026, 12, 9, 13, 1, tzinfo=timezone.utc), {})
    assert [r['sydney_day'] for r in rows(tmp_path) if r['type'] == 'candidate'] == ['2026-12-09', '2026-12-10']


def test_corrupt_ledger_freezes(tmp_path):
    root = tmp_path / 'self_repair'
    root.mkdir()
    ledger = root / 'shadow_ledger.jsonl'
    ledger.write_text('{broken\n')
    path = tmp_path / 'one.json'
    manifest(path)
    try:
        worker(tmp_path, path)
        assert False
    except ValueError:
        pass
    assert ledger.read_text() == '{broken\n'


def test_shadow_failure_does_not_stop_other_steps(tmp_path, monkeypatch):
    repair = sr.SelfRepair(control=tmp_path, now=1795000000)
    calls = []
    for name in ('check_release_activity', 'check_jobs', 'check_holders', 'check_disk', 'check_verifications', 'check_stale_worktrees', 'notify', '_save_state'):
        monkeypatch.setattr(repair, name, lambda name=name: calls.append(name))
    monkeypatch.setattr(shadow, 'observe', lambda *a, **k: (_ for _ in ()).throw(ValueError('broken shadow')))
    report = repair.run()
    assert 'check_holders' in calls and 'notify' in calls
    assert any('shadow 記錄失敗：ValueError' in note for note in report.notes)
    assert not any(x['label'] == 'self_repair.check_shadow' for x in report.unknown)


def test_simulated_budget_and_cooldown(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow.self_repair_classify, 'classify', lambda *a, **k: {
        'fingerprint': 'stable', 'class': 'source_timeout', 'candidate_action': 'recover_slot', 'evidence': []})
    path = tmp_path / 'one.json'
    for run, hour, minute in [('a', 0, 0), ('b', 0, 15), ('c', 0, 30), ('d', 1, 0)]:
        manifest(path, run=run)
        shadow.observe(tmp_path, [('job', path)], datetime(2026, 12, 9, hour, minute, tzinfo=timezone.utc), {})
    assert [r['simulated_reservation'] for r in rows(tmp_path) if r['type'] == 'candidate'] == [True, False, True, False]
