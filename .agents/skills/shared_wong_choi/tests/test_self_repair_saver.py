import json
import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import self_repair_saver as saver

INCIDENT = '2026-12-15-' + 'a' * 20
BASE = 'b' * 40
SHA = 'c' * 40


def candidate(tmp_path):
    root = tmp_path / 'self_repair' / 'ready'
    root.mkdir(parents=True)
    wt = tmp_path / 'wt'
    wt.mkdir()
    record = {'status': 'ready', 'incident_id': INCIDENT, 'worktree': str(wt),
              'base_commit': BASE, 'changed_files': ['tests/test_fix.py'], 'diff': 'diff',
              'expected_result': 'fix the pipeline', 'fingerprint': 'd' * 64, 'label': 'job',
              'writer_families': ['gemini'], 'reviewer': 'review'}
    path = root / (INCIDENT + '.json')
    path.write_text(json.dumps(record))
    return path


def setup(monkeypatch):
    monkeypatch.setattr(saver, 'notify', lambda message: None)
    monkeypatch.setattr(saver.worker, 'tool_env', lambda extra=(): [])
    monkeypatch.setattr(saver.worker.Worker, 'changes', lambda *args: (['tests/test_fix.py'], 'diff'))
    monkeypatch.setattr(saver.review_ai, '_claude', lambda *args, **kwargs: ('SAVE\nSafe.', ''))


def test_dry_run_does_not_call_claude(tmp_path, monkeypatch):
    candidate(tmp_path)
    setup(monkeypatch)
    claude = Mock(side_effect=AssertionError('should not run'))
    monkeypatch.setattr(saver.review_ai, '_claude', claude)
    assert saver.run(tmp_path, tmp_path, True)['status'] == 'dry_run'
    claude.assert_not_called()


def test_save_and_mark_actual_replayed_commit(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    calls = []
    def command(cmd, **kwargs):
        current = json.loads(path.read_text())
        assert current['status'] == 'saving'
        assert current['saving_pid'] == os.getpid()
        assert current['saving_at']
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({'automation_status': 'completed', 'status': 'merged', 'commit': SHA}), '')
    monkeypatch.setattr(saver.subprocess, 'run', command)
    result = saver.run(tmp_path, tmp_path)
    assert result['commit'] == SHA
    record = json.loads(path.read_text())
    assert record['status'] == 'saved' and record['commit_sha'] == SHA
    assert record['verify_after']['deadline']
    assert calls[0][0][:3] == ['./保存.sh', '--path', 'tests/test_fix.py']
    assert '--expected-result' in calls[0][0]


def test_failed_or_unmerged_save_escalates(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    alerts = []
    monkeypatch.setattr(saver, 'notify', alerts.append)
    monkeypatch.setattr(saver.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, '{"status":"pushed"}', ''))
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    assert json.loads(path.read_text())['status'] == 'needs_opus'
    assert (tmp_path / 'self_repair' / 'needs_opus' / path.name).exists()
    assert alerts


def test_changed_candidate_escalates_before_review(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    monkeypatch.setattr(saver.worker.Worker, 'changes', lambda *args: (['tests/test_fix.py'], 'changed'))
    monkeypatch.setattr(saver.review_ai, '_claude', Mock(side_effect=AssertionError('should not review')))
    monkeypatch.setattr(saver, 'notify', lambda message: None)
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    assert json.loads(path.read_text())['status'] == 'needs_opus'


def test_opus_block_escalates_without_save(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    monkeypatch.setattr(saver.review_ai, '_claude', lambda *args, **kw: ('BLOCK\nMissing evidence', ''))
    monkeypatch.setattr(saver.subprocess, 'run', Mock(side_effect=AssertionError('save must not run')))
    monkeypatch.setattr(saver, 'notify', lambda message: None)
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    assert json.loads(path.read_text())['status'] == 'needs_opus'


@pytest.mark.parametrize('reply', ['SHIP', 'ship', 'SHIP\nHOLD', 'save', 'SAVE HOLD', '\nSAVE', ''])
def test_only_exact_first_line_save_approves(tmp_path, monkeypatch, reply):
    path = candidate(tmp_path)
    setup(monkeypatch)
    monkeypatch.setattr(saver.review_ai, '_claude', lambda *args, **kw: (reply, ''))
    save = Mock(side_effect=AssertionError('save must not run'))
    monkeypatch.setattr(saver.subprocess, 'run', save)
    monkeypatch.setattr(saver, 'notify', lambda message: None)
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    assert json.loads(path.read_text())['status'] == 'needs_opus'
    save.assert_not_called()


def test_save_first_line_with_whitespace_and_later_hold_is_accepted(tmp_path, monkeypatch):
    candidate(tmp_path)
    setup(monkeypatch)
    monkeypatch.setattr(saver.review_ai, '_claude', lambda *args, **kw: ('  SAVE  \nHOLD', ''))
    monkeypatch.setattr(saver.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, json.dumps({'automation_status': 'completed', 'status': 'merged', 'commit': SHA}), ''))
    assert saver.run(tmp_path, tmp_path)['status'] == 'saved'


def test_scoring_path_error_escalates(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    monkeypatch.setattr(saver.worker.Worker, 'changes', Mock(side_effect=saver.worker.ScoringPathError('outside allowlist')))
    alerts = []
    monkeypatch.setattr(saver, 'notify', alerts.append)
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    assert json.loads(path.read_text())['status'] == 'needs_opus'
    assert alerts


@pytest.mark.parametrize('alive', [True, False])
def test_interrupted_saving_is_never_retried(tmp_path, monkeypatch, alive):
    path = candidate(tmp_path)
    record = json.loads(path.read_text())
    record.update(status='saving', saving_pid=12345, saving_at='2026-12-15T00:00:00+00:00')
    path.write_text(json.dumps(record))
    setup(monkeypatch)
    monkeypatch.setattr(saver, 'pid_alive', lambda pid: alive)
    save = Mock(side_effect=AssertionError('save must not run'))
    monkeypatch.setattr(saver.subprocess, 'run', save)
    alerts = []
    monkeypatch.setattr(saver, 'notify', alerts.append)
    result = saver.run(tmp_path, tmp_path)
    assert result['status'] == ('skipped_saving' if alive else 'failed')
    assert json.loads(path.read_text())['status'] == ('saving' if alive else 'needs_opus')
    assert bool(alerts) is not alive
    save.assert_not_called()


def test_saved_repair_tells_kelvin_no_followup_and_tier_two_gets_strict_rules(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    name = sorted(saver.worker._PLUMBING_PATHS)[0]
    record = json.loads(path.read_text())
    record['changed_files'] = [name]
    path.write_text(json.dumps(record))
    prompts, sent = [], []
    monkeypatch.setattr(saver.worker.Worker, 'changes', lambda *a: ([name], 'diff'))
    monkeypatch.setattr(saver.review_ai, '_claude', lambda prompt, *a, **k: prompts.append(prompt) or ('SAVE', ''))
    monkeypatch.setattr(saver, 'notify', sent.append)
    monkeypatch.setattr(saver.subprocess, 'run', lambda cmd, **k: subprocess.CompletedProcess(
        cmd, 0, json.dumps({'automation_status': 'completed', 'status': 'merged', 'commit': SHA}), ''))
    assert saver.run(tmp_path, tmp_path)['status'] == 'saved'
    assert saver.TIER2_RULES in prompts[0]
    assert len(sent) == 1 and '唔使你跟進' in sent[0]


def ask_kelvin(tmp_path, day):
    folder = tmp_path / 'self_repair/needs_kelvin'
    folder.mkdir(exist_ok=True)
    (folder / 'x.json').write_text(json.dumps({'fingerprint': 'd' * 64, 'date': day}))


@pytest.mark.parametrize('day', ['2026-12-15', saver.worker.date.today().isoformat()])
def test_candidate_is_held_while_the_same_incident_waits_for_kelvin(tmp_path, monkeypatch, day):
    path = candidate(tmp_path)
    setup(monkeypatch)
    ask_kelvin(tmp_path, day)
    monkeypatch.setattr(saver.subprocess, 'run', Mock(side_effect=AssertionError('must not save')))
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'
    held = json.loads((tmp_path / 'self_repair/needs_opus' / path.name).read_text())
    assert 'waiting for Kelvin' in held['reason']


def test_scoring_evidence_arriving_during_review_stops_the_save(tmp_path, monkeypatch):
    candidate(tmp_path)
    setup(monkeypatch)
    def review(*args, **kwargs):
        ask_kelvin(tmp_path, saver.worker.date.today().isoformat())
        return 'SAVE\nSafe.', ''
    monkeypatch.setattr(saver.review_ai, '_claude', review)
    monkeypatch.setattr(saver.subprocess, 'run', Mock(side_effect=AssertionError('must not save')))
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'


def test_scoring_evidence_added_to_the_bundle_during_review_stops_the_save(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    bundle = tmp_path / 'bundle.json'
    bundle.write_text('{}')
    path.write_text(json.dumps({**json.loads(path.read_text()), 'bundle': str(bundle)}))
    def review(*args, **kwargs):
        bundle.write_text(json.dumps({'stderr_tail': 'au_racing_engine/scoring.py'}))
        return 'SAVE\nSafe.', ''
    monkeypatch.setattr(saver.review_ai, '_claude', review)
    monkeypatch.setattr(saver.subprocess, 'run', Mock(side_effect=AssertionError('must not save')))
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'


def test_scoring_evidence_in_a_later_packet_of_the_same_incident_stops_the_save(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    data = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'x'}, 'stderr_tail': 'au_racing_engine/scoring.py'}
    path.write_text(json.dumps({**json.loads(path.read_text()), 'fingerprint': saver.worker.fingerprint(data)}))
    today = tmp_path / 'self_repair' / saver.worker.date.today().isoformat()
    today.mkdir()
    (today / 'job.json').write_text(json.dumps(data))
    monkeypatch.setattr(saver.subprocess, 'run', Mock(side_effect=AssertionError('must not save')))
    assert saver.run(tmp_path, tmp_path)['status'] == 'failed'


@pytest.mark.parametrize('families, reviewer', [(['codex'], 'review'), (['codex', 'gemini'], 'b_review'), (None, 'review'), (['gemini'], None)])
def test_candidate_reviewed_by_its_own_family_is_never_saved(tmp_path, monkeypatch, families, reviewer):
    path = candidate(tmp_path)
    path.write_text(json.dumps({**json.loads(path.read_text()), 'writer_families': families, 'reviewer': reviewer}))
    setup(monkeypatch)
    saver.run(tmp_path, tmp_path)
    record = json.loads(path.read_text())
    assert record['status'] == 'needs_opus' and '家族' in record['reason']


def test_known_pre_release_main_advance_can_be_rescued(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    output = json.dumps({'status': 'blocked', 'error': 'release branch does not descend from fresh origin/main',
                         'error_code': 'stale_release_base'})
    monkeypatch.setattr(saver.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, output, ''))
    saver.run(tmp_path, tmp_path)
    record = json.loads(path.read_text())
    assert record['status'] == 'needs_opus'
    assert not record.get('saving_at') and not record.get('saving_pid')
    assert not record['reason'].startswith('save ')


def test_legacy_workspace_stale_base_reply_without_error_code_can_be_rescued(tmp_path, monkeypatch):
    path = candidate(tmp_path)
    setup(monkeypatch)
    output = json.dumps({'status': 'blocked', 'error': 'release branch does not descend from fresh origin/main'})
    monkeypatch.setattr(saver.subprocess, 'run', lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, output, ''))
    saver.run(tmp_path, tmp_path)
    record = json.loads(path.read_text())
    assert record['status'] == 'needs_opus'
    assert not record.get('saving_at') and not record.get('saving_pid')
    assert not record['reason'].startswith('save ')


def test_release_base_error_is_exposed_as_structured_pre_release_block(monkeypatch, capsys):
    from shared_wong_choi import release_manager
    def blocked(*args, **kwargs):
        raise release_manager.StaleReleaseBase('release branch does not descend from fresh origin/main')
    monkeypatch.setattr(release_manager, 'prepare_release', blocked)
    assert release_manager.main(['release', '--path', 'x', '--message', 'x']) == 1
    assert json.loads(capsys.readouterr().out)['error_code'] == 'stale_release_base'
