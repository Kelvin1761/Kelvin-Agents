import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import self_repair_worker as worker  # noqa: E402


class FakeRunner:
    def __init__(self, reviews=('SHIP',), quota=True, reviewer_fail=False, changed_scoring=False):
        self.reviews = list(reviews)
        self.quota = quota
        self.reviewer_fail = reviewer_fail
        self.changed_scoring = changed_scoring
        self.calls = []
        self.writer = 0
        self.wt = None

    def __call__(self, cmd, cwd=None, timeout=None):
        self.calls.append(cmd)
        out, rc, err = '', 0, ''
        if 'route' in cmd:
            task = cmd[cmd.index('route') + 1]
            out = 'route info\n' + json.dumps({'role': ('grunt' if task == 'heavy' else 'review') if self.quota else None,
                                                'provider': 'codex' if self.quota else None})
        elif 'worktree' in cmd and 'add' in cmd:
            tree = Path(cmd[-2])
            tree.mkdir(parents=True)
            if '--detach' not in cmd:
                self.wt = tree
        elif 'rev-parse' in cmd:
            out = 'abcdef\n'
        elif 'ls-files' in cmd:
            out = 'tests/test_fix.py\0' if self.writer else ''
        elif 'diff' in cmd and '--name-only' in cmd:
            out = ('hkjc_racing_engine/score.py' if self.changed_scoring else '.agents/skills/shared_wong_choi/dashboard_publish_lock.py') + '\0'
        elif 'diff' in cmd:
            out = 'diff --git a/.agents/skills/shared_wong_choi/dashboard_publish_lock.py b/.agents/skills/shared_wong_choi/dashboard_publish_lock.py\n+fix\n'
        elif 'run' in cmd and any(x in cmd for x in ('grunt', 'review', 'review_sol')):
            role = cmd[cmd.index('run') + 1]
            if role == 'grunt':
                self.writer += 1
                test = self.wt / 'tests/test_fix.py'
                test.parent.mkdir(exist_ok=True)
                test.write_text('def test_fix(): pass\n')
                out = 'EXPECTED_RESULT: pipeline runs correctly\nREGRESSION_TEST: tests/test_fix.py::test_fix'
            elif role == 'review' and self.reviewer_fail:
                self.reviewer_fail = False
                return subprocess.CompletedProcess(cmd, 1, '', 'failed')
            else:
                out = self.reviews.pop(0) + '\nCONTENT_RULES: OK\nReview details.'
            Path(cmd[cmd.index('--out') + 1]).write_text(out)
        elif '-m' in cmd and 'pytest' in cmd:
            if cwd and Path(cwd).name.startswith('self-repair-baseline-'):
                rc, out = 1, 'FAILED tests/test_fix.py::test_fix - AssertionError'
            else:
                out = 'PASSED tests/test_fix.py::test_fix\n1 passed'
        elif '-c' in cmd and 'job_freshness' in cmd[cmd.index('-c') + 1]:
            out = json.dumps({'label': cmd[-1], 'registered': True, 'fresh': True, 'state': 'succeeded'})
        elif cmd[0] == './檢查.sh':
            out = 'checks passed'
        return subprocess.CompletedProcess(cmd, rc, out, err)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "scoring_dependencies", lambda wt, base: set())
    monkeypatch.setattr(worker, "direct_scoring_dependencies", lambda wt, base: set())
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.wongchoi_data_root').write_text('/data')
    control = tmp_path / 'control'
    day = date(2026, 12, 15)
    folder = control / 'self_repair' / day.isoformat()
    folder.mkdir(parents=True)
    def packet(label='job', extra=None):
        bundle = {'label': label, 'cause': {'label': label, 'state': 'failed', 'exit': 1, 'error': 'ValueError'}}
        triage = {'label': label, 'decision': 'opus_handle', 'ai': extra or {}}
        (folder / (label + '.json')).write_text(json.dumps(bundle))
        (folder / (label + '.triage.json')).write_text(json.dumps(triage))
        return folder / (label + '.triage.json'), folder / (label + '.json')
    def make(runner, **kwargs):
        return worker.Worker(repo, control, tmp_path / 'trees', runner, today=day, **kwargs)
    return packet, make, control, day


def test_protected_diagnosis_stops_before_external_calls(env):
    packet, make, control, _ = env
    fake = FakeRunner()
    result = make(fake).process(*packet(extra={'evidence': ['hkjc_racing_engine/score.py:1']}))
    assert result['status'] == 'needs_kelvin'
    assert not fake.calls
    assert (control / 'self_repair/needs_kelvin' / (result['incident_id'] + '.json')).exists()


def test_ship_queue_with_tests_and_marker(env):
    packet, make, control, _ = env
    fake = FakeRunner()
    result = make(fake).process(*packet())
    assert result['status'] == 'ready'
    assert result['changed_files'] == ['.agents/skills/shared_wong_choi/dashboard_publish_lock.py', 'tests/test_fix.py']
    assert result['review'].startswith('SHIP') and result['expected_result']
    brief = next(Path(cmd[cmd.index('--prompt-file') + 1]).read_text() for cmd in fake.calls
                 if 'run' in cmd and 'review' in cmd)
    assert all(term in brief for term in ('parameters or flags', 'exit codes', 'decision conditions',
                                          'notification conditions', 'recipient audience', 'CONTENT_RULES: OK'))
    assert len(result['tests']) == 6
    assert result['scoring_reach']['status'] == 'advisory'
    assert (Path(result['worktree']) / '.wongchoi_data_root').read_text() == '/data'
    assert json.loads((control / 'self_repair/ready' / (result['incident_id'] + '.json')).read_text()) == result
    assert all(not any(s in cmd for s in ('push', 'commit', 'launchctl')) for cmd in fake.calls)


def test_fix_then_second_round_includes_review(env):
    packet, make, _, _ = env
    fake = FakeRunner(reviews=('FIX', 'SHIP'))
    result = make(fake).process(*packet())
    assert result['status'] == 'ready' and fake.writer == 2
    prompt = next(c for c in reversed(fake.calls) if 'grunt' in c)
    assert 'Review details' in Path(prompt[prompt.index('--prompt-file') + 1]).read_text()


def test_two_failed_rounds_escalate(env):
    packet, make, _, _ = env
    fake = FakeRunner(reviews=('FIX', 'FIX'))
    result = make(fake).process(*packet())
    assert result['status'] == 'needs_opus' and fake.writer == 2
    assert len(result['reviews']) == 2
    assert not any('pytest' in c for c in fake.calls)


def test_duplicate_within_week_and_reopens_after_week(env):
    packet, make, _, day = env
    fake = FakeRunner()
    instance = make(fake)
    paths = packet()
    assert instance.process(*paths)['status'] == 'ready'
    count = len(fake.calls)
    instance.today = day + timedelta(days=6)
    assert instance.process(*paths)['status'] == 'duplicate'
    assert len(fake.calls) == count
    instance.today = day + timedelta(days=7)
    fake.reviews = ['SHIP']
    assert instance.process(*paths)['status'] == 'ready'


def test_daily_limit(env):
    packet, make, _, _ = env
    fake = FakeRunner()
    instance = make(fake, daily_limit=1)
    assert instance.process(*packet('first'))['status'] == 'ready'
    count = len(fake.calls)
    assert instance.process(*packet('second'))['status'] == 'daily_limit'
    assert len(fake.calls) == count


def test_no_quota_does_not_reserve_or_create_tree(env):
    packet, make, control, _ = env
    fake = FakeRunner(quota=False)
    assert make(fake).process(*packet())['status'] == 'no_quota'
    assert not (control / 'self_repair/worker-state.json').exists()
    assert not any('worktree' in cmd for cmd in fake.calls)


def test_no_quota_stops_processing_the_day(env):
    packet, make, _, _ = env
    packet('first')
    packet('second')
    fake = FakeRunner(quota=False)
    assert [result['status'] for result in make(fake).run_day()] == ['no_quota']
    assert len(fake.calls) == 1


def test_no_reviewer_quota_stops_processing_the_day(env):
    packet, make, _, _ = env
    packet('first')
    packet('second')

    class NoReviewQuota(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, json.dumps({'role': None, 'provider': None}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    fake = NoReviewQuota()
    results = make(fake).run_day()
    assert [r['reason'] for r in results] == ['no reviewer quota']
    assert fake.writer == 1


def test_modified_scoring_file_is_blocked(env):
    packet, make, _, _ = env
    result = make(FakeRunner(changed_scoring=True)).process(*packet())
    assert result['status'] == 'needs_kelvin'


def test_renamed_scoring_file_is_blocked(env):
    packet, make, _, _ = env

    class RenamedScoring(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'diff' in cmd and '--name-only' in cmd:
                self.calls.append(cmd)
                output = ('hkjc_racing_engine/score.py\0pipeline.py\0' if '--no-renames' in cmd
                          else 'pipeline.py\0')
                return subprocess.CompletedProcess(cmd, 0, output, '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    assert make(RenamedScoring()).process(*packet())['status'] == 'needs_kelvin'


def test_fallback_review_sol_and_block(env):
    packet, make, _, _ = env
    fake = FakeRunner(reviews=('BLOCK',), reviewer_fail=True)
    assert make(fake).process(*packet())['status'] == 'needs_opus'
    assert not any('run' in cmd and 'review_sol' in cmd for cmd in fake.calls)
    assert sum('route' in cmd and 'review' in cmd for cmd in fake.calls) == 2


def test_route_selected_sol_is_used_directly(env):
    packet, make, _, _ = env

    class SolRoute(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, json.dumps({'role': 'review_sol', 'provider': 'codex'}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    fake = SolRoute()
    assert make(fake).process(*packet())['status'] == 'ready'
    assert any('run' in cmd and 'review_sol' in cmd for cmd in fake.calls)
    assert not any('run' in cmd and 'review' in cmd for cmd in fake.calls)


@pytest.mark.parametrize('text', ['SHIP\nFIX', 'I think SHIP', ''])
def test_ambiguous_verdict_rejected(text):
    assert worker.verdict(text) is None


def test_corrupt_state_fails_closed(env):
    packet, make, control, _ = env
    (control / 'self_repair/worker-state.json').write_text('{')
    fake = FakeRunner()
    with pytest.raises(ValueError):
        make(fake).process(*packet())
    assert not fake.calls


def test_failed_test_keeps_evidence_out_of_ready(env):
    packet, make, control, _ = env

    class FailedTest(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'pytest' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, 'failed regression', '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(FailedTest()).process(*packet())
    assert result['status'] == 'needs_opus'
    assert any(row['returncode'] == 1 for row in result['tests'])
    assert any('failed regression' in row['output'] for row in result['tests'])
    assert not (control / 'self_repair/ready' / (result['incident_id'] + '.json')).exists()


@pytest.mark.parametrize('baseline_rc,baseline_output', [(0, '1 passed'), (2, 'collection error'), (1, 'ERROR importing test')])
def test_baseline_must_show_test_failure(env, baseline_rc, baseline_output):
    packet, make, _, _ = env

    class Baseline(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'pytest' in cmd and cwd and Path(cwd).name.startswith('self-repair-baseline-'):
                return subprocess.CompletedProcess(cmd, baseline_rc, baseline_output, '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(Baseline()).process(*packet())
    assert result['status'] == 'needs_opus'
    assert 'baseline regression' in result['reason']


@pytest.mark.parametrize('check', [
    {'registered': None},
    {'registered': True, 'fresh': True, 'state': 'failed'},
])
def test_job_freshness_fails_closed(env, check):
    packet, make, _, _ = env

    class Freshness(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if '-c' in cmd and 'job_freshness' in cmd[cmd.index('-c') + 1]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps({'label': cmd[-1], **check}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(Freshness()).process(*packet())
    assert result['status'] == 'needs_opus'
    assert 'job ' in result['reason']


def test_reads_daily_triage_and_skips_other_decisions(env):
    packet, make, _, _ = env
    triage, _ = packet('skip')
    triage.write_text(json.dumps({'decision': 'opus_review'}))
    other, _ = packet('eligible')
    other.write_text(json.dumps({'decision': 'unknown'}))
    fake = FakeRunner()
    statuses = {item['status'] for item in make(fake).run_day()}
    assert statuses == {'ready', 'skipped_decision'}
    assert fake.writer == 1


@pytest.mark.parametrize('name', [
    '.agents/skills/au_racing/au_daily_auto/weights.json',
    '.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py',
    '.agents/scripts/golden_snapshot.py', '.agents/scripts/data_contract.py',
    '.agents/scripts/health_sweep.py',
    '.agents/scripts/monitor.py', '.agents/scripts/release_manager.py',
    '.agents/scripts/install_launchd.py', '檢查.sh', '健康.sh', '保存.sh',
    'au_racing_engine/score.py', '.agents/skills/shared_wong_choi/config.json',
    '.agents/skills/shared_wong_choi/model.py',
    'Horse_Racing_Dashboard/scoring.py', 'docs/model-evaluation-contract.md',
    'Horse_Racing_Dashboard/multisport_exporter.py',
    'Horse_Racing_Dashboard/static_template.py',
    '.agents/skills/nba/nba_daily_auto/release_scheduler.py',
    '.agents/skills/nba/nba_daily_auto/install_scheduler.py',
    '.agents/skills/nba/nba_daily_auto/health_notify.py',
    '.agents/skills/nba/nba_daily_auto/odds_extract_scheduler.py',
    '.agents/scripts/other_job_freshness.py',
])
def test_forbidden_paths_fail_closed(name):
    assert not worker.allowed_path(name)


@pytest.mark.parametrize('name', [
    '.agents/skills/shared_wong_choi/dashboard_publish_lock.py',
    '.agents/skills/au_racing/au_daily_auto/au_notify.py', 'tests/test_fix.py',
    '.agents/scripts/job_freshness.py', '.agents/scripts/unsaved_work_audit.py',
    '.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py',
    '.agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh',
    'tennis-wong-choi/src/tennis_wc/publish/telegram.py',
    '.agents/skills/shared_racing/post_success_hooks/scripts/cloudflare_deploy_hook.py',
    'Horse_Racing_Dashboard/deploy.sh',
])
def test_allowed_path_shapes(name):
    assert worker.allowed_path(name)


@pytest.mark.parametrize('text', ['explanation\nSHIP', 'SHIP\nBLOCK: reason',
                                  'SHIP\nFIX: concern', 'SHIP\nnot a blocker: fix it'])
def test_ship_must_be_first_and_have_no_negative_verdict(text):
    assert worker.verdict(text) is None


def test_quota_loss_before_writer_stops_and_records(env):
    packet, make, _, _ = env
    class QuotaLoss(FakeRunner):
        routes = 0
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'heavy' in cmd:
                self.routes += 1
                if self.routes == 2:
                    self.quota = False
            return super().__call__(cmd, cwd, timeout)
    fake = QuotaLoss()
    result = make(fake).process(*packet())
    assert result['status'] == 'needs_opus' and 'quota' in result['reason']
    assert fake.writer == 0


def test_sol_fallback_only_after_route_selects_sol(env):
    packet, make, _, _ = env
    class Fallback(FakeRunner):
        routes = 0
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd:
                self.routes += 1
                if self.routes == 2:
                    self.calls.append(cmd)
                    return subprocess.CompletedProcess(cmd, 0, json.dumps({'role': 'review_sol', 'provider': 'codex'}), '')
            return super().__call__(cmd, cwd, timeout)
    fake = Fallback(reviewer_fail=True)
    result = make(fake).process(*packet())
    assert result['status'] == 'ready'
    assert fake.routes >= 2
    assert any('run' in cmd and 'review_sol' in cmd for cmd in fake.calls)


def test_quota_loss_after_review_stops_before_verification(env):
    packet, make, _, _ = env
    class QuotaLoss(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd and self.writer and any('run' in c and 'review' in c for c in self.calls):
                self.quota = False
            return super().__call__(cmd, cwd, timeout)
    fake = QuotaLoss()
    result = make(fake).process(*packet())
    assert result['status'] == 'needs_opus' and result['reason'] == 'no quota before verification'
    assert not any('pytest' in cmd for cmd in fake.calls)


def test_unregistered_job_is_recorded_without_blocking(env):
    packet, make, _, _ = env

    class Unregistered(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if '-c' in cmd and 'job_freshness' in cmd[cmd.index('-c') + 1]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(
                    {'label': cmd[-1], 'registered': False}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(Unregistered()).process(*packet())
    assert result['freshness'] == 'unregistered'
    assert len(result['tests']) == 6
    assert result['scoring_reach']['status'] == 'advisory'
    assert result['status'] == 'ready'


def test_stale_nonfailed_job_does_not_block(env):
    packet, make, _, _ = env

    class Stale(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if '-c' in cmd and 'job_freshness' in cmd[cmd.index('-c') + 1]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(
                    {'label': cmd[-1], 'registered': True, 'fresh': False, 'state': 'succeeded'}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(Stale()).process(*packet())
    assert result['freshness']['fresh'] is False
    assert result['status'] == 'needs_opus'


def test_saved_verification_paths_and_idempotency(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    incident = result['incident_id']
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    sha = 'a' * 40
    record = worker.mark_saved(incident, sha, saved, control=control)
    assert record['verify_after']['deadline'] == (saved + timedelta(hours=24)).isoformat()
    assert worker.mark_saved(incident, sha, saved, control=control) == record
    with pytest.raises(ValueError):
        worker.mark_saved(incident, 'b' * 40, saved, control=control)
    sent = []
    observation = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
                   'at': (saved + timedelta(hours=1)).isoformat()}
    success = lambda job: {'state': 'success', 'current_run_evidence': True,
                           'completed_at': (saved + timedelta(hours=2)).isoformat()}
    outcome = worker.verify_saved(control, [observation], success, lambda text: (sent.append(text) or {'ok': True}),
                                  saved + timedelta(hours=3))[0]
    assert outcome['status'] == 'regressed' and outcome['needs_opus']
    assert len(sent) == 1
    assert json.loads((control / 'self_repair/needs_opus' / (incident + '.json')).read_text())['regression_notified']
    worker.verify_saved(control, [observation], success, lambda text: (sent.append(text) or {'ok': True}), saved + timedelta(hours=4))
    assert len(sent) == 1


def test_saved_verified_only_after_deadline(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    stale = lambda job: {'state': 'succeeded', 'current_run_evidence': True, 'completed_at': saved.isoformat()}
    notify = lambda text: pytest.fail('unexpected notification')
    assert worker.verify_saved(control, [], stale, notify, saved + timedelta(hours=1))[0]['status'] == 'saved'
    check = lambda job: {'state': 'success', 'current_run_evidence': True,
                         'completed_at': (saved + timedelta(hours=2)).isoformat()}
    assert worker.verify_saved(control, [], check, notify, saved + timedelta(hours=3))[0]['status'] == 'saved'
    outcome = worker.verify_saved(control, [], check, notify, saved + timedelta(hours=24))[0]
    assert outcome['status'] == 'verified' and outcome['verification_reason'] == 'deadline'



def test_mark_saved_rejects_bad_inputs_and_retry_notification(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        worker.mark_saved('../bad', 'a' * 40, saved, control=control)
    with pytest.raises(ValueError):
        worker.mark_saved(result['incident_id'], 'short', saved, control=control)
    with pytest.raises(ValueError):
        worker.mark_saved(result['incident_id'], 'a' * 40, '2026-12-15T00:00:00', control=control)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    observation = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
                   'at': (saved + timedelta(minutes=1)).isoformat()}
    calls = []
    def notify(text):
        calls.append(text)
        return {'ok': len(calls) > 1}
    for _ in range(3):
        worker.verify_saved(control, [observation], lambda job: {}, notify, saved + timedelta(hours=1))
    assert len(calls) == 2


def test_cli_mark_saved_and_nonmatching_observations(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    proc = subprocess.run([sys.executable, str(Path(worker.__file__)), 'mark-saved', '--control', str(control),
                           '--incident', result['incident_id'], '--commit', 'a' * 40,
                           '--saved-at', saved.isoformat()], capture_output=True, text=True)
    assert proc.returncode == 0 and json.loads(proc.stdout)['status'] == 'saved'
    cause = {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'}
    observations = [{'cause': cause, 'at': saved.isoformat()},
                    {'cause': dict(cause, error='Other'), 'at': (saved + timedelta(minutes=1)).isoformat()}]
    success = lambda label: {'state': 'succeeded', 'current_run_evidence': False,
                             'completed_at': (saved + timedelta(minutes=2)).isoformat()}
    assert worker.verify_saved(control, observations, success, lambda msg: False,
                               saved + timedelta(hours=1))[0]['status'] == 'saved'
    assert worker.verify_saved(control, [], success, lambda msg: False,
                               saved + timedelta(hours=25), allow_completion=False)[0]['status'] == 'saved'


def test_disabled_telegram_does_not_acknowledge(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    event = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
             'at': (saved + timedelta(minutes=1)).isoformat()}
    row = worker.verify_saved(control, [event], lambda job: {},
                              lambda msg: {'ok': True, 'status': 'disabled', 'sent_parts': 0},
                              saved + timedelta(hours=1))[0]
    assert row['status'] == 'regressed' and not row.get('regression_notified')


@pytest.mark.parametrize('output', ['1 skipped', '1 xfailed', 'PASSED tests/test_fix.py::other', ''])
def test_after_requires_exact_passed_node(env, output):
    packet, make, _, _ = env
    class NotPassed(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'pytest' in cmd and Path(cwd).name.startswith('self-repair-') and not Path(cwd).name.startswith('self-repair-baseline-'):
                return subprocess.CompletedProcess(cmd, 0, output, '')
            return super().__call__(cmd, cwd, timeout)
    assert make(NotPassed()).process(*packet())['status'] == 'needs_opus'


def test_recurrence_window_includes_deadline_but_not_after(env):
    packet, make, control, _ = env
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    result = make(FakeRunner()).process(*packet())
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    cause = {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'}
    event = {'cause': cause, 'at': (saved + timedelta(hours=24, seconds=1)).isoformat()}
    row = worker.verify_saved(control, [event], lambda job: {}, lambda msg: pytest.fail('late alert'),
                              saved + timedelta(hours=25))[0]
    assert row['status'] == 'verified'


def test_scoring_overlap_and_scan_failure_stop(env, monkeypatch):
    packet, make, _, _ = env
    monkeypatch.setattr(worker, 'direct_scoring_dependencies', lambda wt, base: {'.agents/skills/shared_wong_choi/dashboard_publish_lock.py'})
    assert make(FakeRunner()).process(*packet())['status'] == 'needs_kelvin'


def test_dependency_scan_fails_closed_on_missing_roots(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    with pytest.raises(worker.ScoringPathError):
        worker.scoring_dependencies(tmp_path, 'HEAD')


def test_scoring_graph_finds_transitive_base_dependency_and_parse_failure(tmp_path, monkeypatch):
    sources = {root + '/core.py': '' for root in worker._SCORING_ROOTS}
    root = worker._SCORING_ROOTS[1] + '/core.py'
    shared = '.agents/scripts/hkjc_overseas_formsheet.py'
    sources[root] = 'import intermediary\n'
    sources['.agents/scripts/intermediary.py'] = 'from hkjc_overseas_formsheet import MARGIN_WORDS\n'
    sources[shared] = 'MARGIN_WORDS = {}\n'
    for name, source in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    # Candidate removes the edge; the pristine graph still protects its target.
    (tmp_path / root).write_text('pass\n')
    def fake_git(cmd, **kwargs):
        if cmd[1] == 'ls-tree':
            output = '\n'.join(sources)
        else:
            output = sources[cmd[-1].split(':', 1)[1]]
        return subprocess.CompletedProcess(cmd, 0, output, '')
    monkeypatch.setattr(worker.subprocess, 'run', fake_git)
    assert shared in worker.scoring_dependencies(tmp_path, 'base')
    (tmp_path / root).write_text('def broken(:\n')
    with pytest.raises(worker.ScoringPathError, match='scan failed'):
        worker.scoring_dependencies(tmp_path, 'base')


@pytest.mark.parametrize('source', [
    'import importlib\nimportlib.import_module(target)',
    'from importlib import import_module as load\nload(target)',
    'from runpy import run_path as execute\nexecute(path)',
    '__import__(target)',
    'import importlib.util\nimportlib.util.spec_from_file_location("x", path)',
    'import runpy\nrunpy.run_path(path)',
])
def test_dynamic_import_protects_entire_source_directory(tmp_path, monkeypatch, source):
    sources = {root + '/core.py': '' for root in worker._SCORING_ROOTS}
    root = worker._SCORING_ROOTS[0] + '/core.py'
    sibling = str(Path(root).parent / 'nested/automation.py')
    sources[root] = source
    sources[sibling] = 'pass'
    for name, value in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    def fake_git(cmd, **kwargs):
        output = '\n'.join(sources) if cmd[1] == 'ls-tree' else sources[cmd[-1].split(':', 1)[1]]
        return subprocess.CompletedProcess(cmd, 0, output, '')
    monkeypatch.setattr(worker.subprocess, 'run', fake_git)
    diagnostics = set()
    assert sibling in worker.scoring_dependencies(tmp_path, 'base', diagnostics)
    assert any(row[0] == root for row in diagnostics)



def test_engine_direction_and_resource_protection(tmp_path, monkeypatch):
    sources = {root + '/core.py': '' for root in worker._SCORING_ROOTS}
    root = worker._SCORING_ROOTS[1] + '/core.py'
    sources[root] = 'from pathlib import Path\np = Path("resources") / "frozen.json"\n'
    orchestrator = '.agents/skills/hkjc_racing/hkjc_daily_auto/orchestrator.py'
    unrelated = '.agents/skills/hkjc_racing/hkjc_daily_auto/unrelated.py'
    sources[orchestrator] = 'import core\nimport unrelated\n'
    sources[unrelated] = 'pass\n'
    asset = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/resources/frozen.json'
    fallback = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/resources/other.json'
    sources[asset] = sources[fallback] = '{}'
    for name, value in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    def fake_git(cmd, **kwargs):
        output = '\n'.join(sources) if cmd[1] == 'ls-tree' else sources[cmd[-1].split(':', 1)[1]]
        return subprocess.CompletedProcess(cmd, 0, output, '')
    monkeypatch.setattr(worker.subprocess, 'run', fake_git)
    result = worker.scoring_dependencies(tmp_path, 'base')
    assert asset in result and fallback in result
    assert orchestrator not in result and unrelated not in result
    (tmp_path / root).write_text('import unrelated\n')
    assert unrelated in worker.scoring_dependencies(tmp_path, 'base')

def test_recurrence_at_deadline_is_regression(env):
    packet, make, control, _ = env
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    result = make(FakeRunner()).process(*packet())
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    event = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
             'at': (saved + timedelta(hours=24)).isoformat()}
    row = worker.verify_saved(control, [event], lambda job: {}, lambda msg: {'ok': True},
                              saved + timedelta(hours=25))[0]
    assert row['status'] == 'regressed'


def test_advisory_overlap_does_not_block(env, monkeypatch):
    packet, make, _, _ = env
    monkeypatch.setattr(worker, 'scoring_dependencies', lambda wt, base: {'.agents/skills/shared_wong_choi/dashboard_publish_lock.py'})
    result = make(FakeRunner()).process(*packet())
    assert result['status'] == 'ready'
    assert result['scoring_reach']['changed_files'] == ['.agents/skills/shared_wong_choi/dashboard_publish_lock.py']


@pytest.mark.parametrize('platform', ['au', 'hkjc'])
def test_golden_failure_escalates_to_kelvin(env, platform):
    packet, make, _, _ = env
    class GoldenFailure(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if '--platform' in cmd and cmd[-1] == platform:
                return subprocess.CompletedProcess(cmd, 1, 'scores moved', '')
            return super().__call__(cmd, cwd, timeout)
    result = make(GoldenFailure()).process(*packet())
    assert result['status'] == 'needs_kelvin'
    assert platform in result['reason']


def test_direct_dependencies_one_hop_and_literal_path(tmp_path, monkeypatch):
    sources = {root + '/core.py': '' for root in worker._SCORING_ROOTS}
    root = worker._SCORING_ROOTS[0] + '/core.py'
    sources[root] = 'import intermediary\nfrom importlib.util import spec_from_file_location as load\nload("x", "data/target.py")\n'
    sources['pkg/intermediary.py'] = 'import indirect\n'
    sources['pkg/indirect.py'] = 'pass\n'
    sources['data/target.py'] = 'pass\n'
    for name, source in sources.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    def fake_git(cmd, **kwargs):
        output = '\n'.join(sources) if cmd[1] == 'ls-tree' else sources[cmd[-1].split(':', 1)[1]]
        return subprocess.CompletedProcess(cmd, 0, output, '')
    monkeypatch.setattr(worker.subprocess, 'run', fake_git)
    direct = worker.direct_scoring_dependencies(tmp_path, 'base')
    assert {'pkg/intermediary.py', 'data/target.py'} <= direct
    assert 'pkg/indirect.py' not in direct


@pytest.mark.parametrize('name', [
    '.agents/scripts/hkjc_formline_dedupe.py',
    '.agents/scripts/hkjc_profile_scraper.py',
    '.agents/skills/au_racing/au_daily_auto/au_fetch.py',
    '.agents/skills/shared_wong_choi/source_extract.py',
    '.agents/skills/shared_wong_choi/parser/io.py',
    '.agents/skills/shared_wong_choi/facts_builder.py',
    '.agents/skills/shared_wong_choi/logic_builder.py',
    '.agents/skills/shared_wong_choi/horse_formsheet.py',
    '.agents/skills/shared_wong_choi/market_price_io.py',
    '.agents/skills/shared_wong_choi/odds_extractor.py',
    '.agents/skills/shared_wong_choi/my_corpus_io.py',
    '.agents/skills/shared_wong_choi/field_health.py',
    '.agents/skills/shared_wong_choi/data_contract.py',
    'tests/test_profile_scraper.py',
])
def test_input_producers_are_never_allowed(name):
    assert not worker.allowed_path(name)


@pytest.mark.parametrize('name', [
    '.agents/scripts/hkjc_formline_dedupe.py',
    '.agents/scripts/hkjc_profile_scraper.py',
])
def test_input_producer_change_escalates_to_kelvin(env, name):
    packet, make, _, _ = env
    class InputChange(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'diff' in cmd and '--name-only' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, name + '\0', '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)
    assert make(InputChange()).process(*packet())['status'] == 'needs_kelvin'


@pytest.mark.parametrize('name', sorted(worker._OPUS_PATHS))
def test_opus_paths_review_and_verify_but_never_ready(env, name):
    packet, make, _, _ = env
    class OpusChange(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'diff' in cmd and '--name-only' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, name + '\0', '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)
    fake = OpusChange()
    result = make(fake).process(*packet())
    assert result['status'] == 'needs_opus'
    assert result['reason'] == 'changed file requires Opus review'
    assert len(result['tests']) == 6
    assert any('run' in cmd and 'review' in cmd for cmd in fake.calls)


@pytest.mark.parametrize('line', ['', 'CONTENT_RULES: OK extra', ' CONTENT_RULES: OK'])
def test_ship_requires_exact_content_rules_line(env, line):
    packet, make, _, _ = env
    class MissingRules(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            result = super().__call__(cmd, cwd=cwd, timeout=timeout)
            if 'run' in cmd and 'review' in cmd:
                path = Path(cmd[cmd.index('--out') + 1])
                path.write_text('SHIP\n' + line)
            return result
    result = make(MissingRules()).process(*packet())
    assert result['status'] == 'needs_opus'
    assert result['reason'] == 'review missing CONTENT_RULES: OK'


def test_unknown_infrastructure_paths_not_ready():
    assert not worker.allowed_path('.agents/skills/nba/nba_daily_auto/example_scheduler.py')
    assert not worker.allowed_path('.agents/scripts/other_notify.py')
