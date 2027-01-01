import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import self_repair_worker as worker  # noqa: E402


def _route(cmd, *available, unhealthy=()):
    """照 codex_delegate route --json 嘅真實格式（test_worker_reads_the_real_route_output 對住真 code 核過）。"""
    first = available[0] if available else (None, None)
    return subprocess.CompletedProcess(cmd, 0, 'route info\n' + json.dumps(
        {'role': first[0], 'provider': first[1], 'available': [list(x) for x in available],
         'unhealthy': [list(x) for x in unhealthy]}), '')


ASTRA, SOL, NEON = ('review', 'codex'), ('review_sol', 'codex'), ('b_review', 'gemini')
HELIUM, TERRA, LUNA = ('work', 'gemini'), ('grunt', 'codex'), ('chore', 'codex')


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
            return _route(cmd, *([{'heavy': HELIUM, 'review': ASTRA}[task]] if self.quota and task != 'edit' else []))
        elif 'worktree' in cmd and 'add' in cmd:
            tree = Path(cmd[-2])
            tree.mkdir(parents=True)
            if '--detach' not in cmd:
                self.wt = tree
        elif 'rev-parse' in cmd:
            out = 'abcdef\n'
        elif 'ls-files' in cmd:
            out = 'tests/test_fix.py\0' if (Path(cwd) / 'tests/test_fix.py').exists() else ''
        elif 'diff' in cmd and '--name-only' in cmd:
            out = ('hkjc_racing_engine/score.py' if self.changed_scoring else '.agents/skills/shared_wong_choi/dashboard_publish_lock.py') + '\0'
        elif 'diff' in cmd:
            out = 'diff --git a/.agents/skills/shared_wong_choi/dashboard_publish_lock.py b/.agents/skills/shared_wong_choi/dashboard_publish_lock.py\n+fix\n'
        elif 'run' in cmd and any(x in cmd for x in ('work', 'review', 'review_sol')):
            role = cmd[cmd.index('run') + 1]
            if role == 'work':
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
        if label.startswith('notice-'):
            bundle.update(label='notice.' + label, notice_text='❌ 故障')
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
    prompt = next(c for c in reversed(fake.calls) if 'work' in c)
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
    assert all('route' in cmd for cmd in fake.calls) and sum('heavy' in cmd for cmd in fake.calls) == 2      # 一單：有冇人、係咪模型壞


def test_no_reviewer_quota_stops_processing_the_day(env):
    packet, make, _, _ = env
    packet('first')
    packet('second')

    class NoReviewQuota(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd and self.writer:      # 開工之後先冇
                self.calls.append(cmd)
                return _route(cmd)
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    fake = NoReviewQuota()
    results = make(fake).run_day()
    assert [(r['status'], r.get('reason')) for r in results] == [('needs_opus', 'no reviewer quota'), ('no_quota', None)]
    assert fake.writer == 1      # 第二單問過派工表就停，冇開工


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
    assert sum('run' in cmd and 'review' in cmd for cmd in fake.calls) == 1      # 冇其他人選：唔會自己派 Sol


def test_route_selected_sol_is_used_directly(env):
    packet, make, _, _ = env

    class SolRoute(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'review' in cmd:
                self.calls.append(cmd)
                return _route(cmd, SOL)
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
                if any('run' in c and 'review' in c for c in self.calls):
                    self.calls.append(cmd)
                    return _route(cmd, SOL)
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


@pytest.mark.parametrize('state', ['succeeded', 'failed'])
def test_still_broken_job_is_recorded_but_does_not_block_its_own_repair(env, state):
    packet, make, _, _ = env

    class Stale(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if '-c' in cmd and 'job_freshness' in cmd[cmd.index('-c') + 1]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(
                    {'label': cmd[-1], 'registered': True, 'fresh': False, 'state': state}), '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)

    result = make(Stale()).process(*packet())
    assert result['freshness']['fresh'] is False
    assert result['status'] == 'ready'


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
    assert outcome['status'] == 'verified' and outcome['verification_reason'] == 'healthy run after release'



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


def test_recurrence_after_deadline_still_counts_until_verified(env):
    packet, make, control, _ = env
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    result = make(FakeRunner()).process(*packet())
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    cause = {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'}
    event = {'cause': cause, 'at': (saved + timedelta(hours=24, seconds=1)).isoformat()}
    row = worker.verify_saved(control, [event], lambda job: {}, lambda msg: {'ok': True},
                              saved + timedelta(hours=25))[0]
    assert row['status'] == 'regressed'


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


@pytest.mark.parametrize('name', sorted(worker.STRICT_PATHS))
def test_main_scheduler_repairs_are_ready_as_tier_two(env, name):
    packet, make, _, _ = env
    class OpusChange(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'diff' in cmd and '--name-only' in cmd:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, name + '\0', '')
            return super().__call__(cmd, cwd=cwd, timeout=timeout)
    fake = OpusChange()
    result = make(fake).process(*packet())
    assert result['status'] == 'ready' and result['tier'] == 2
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


def test_tool_failure_never_counts_as_an_attempt(env):
    """2026-12-15 至 12-23：launchd 搵唔到 codex，11 單即死，仲被當「七日內試過」。"""
    packet, make, _, _ = env
    paths = packet()
    first = make(FakeRunner()).process(*paths)
    assert make(FakeRunner()).process(*paths)['status'] == 'duplicate'
    root = make(FakeRunner()).root
    worker.atomic_json(root / 'needs_opus' / (first['incident_id'] + '.json'),
                       {'reason': 'command failed (1): 錯誤：codex CLI 唔喺 PATH'})
    assert make(FakeRunner(), daily_limit=1).process(*paths)['status'] == 'ready'
    assert make(FakeRunner()).process(*paths)['status'] == 'duplicate'      # 只豁免一次
    assert (root / 'tool_missing' / (first['incident_id'] + '.json')).exists()


def test_gemini_writer_route_is_used(env):
    packet, make, _, _ = env
    class Gemini(FakeRunner):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'route' in cmd and 'heavy' in cmd:
                return _route(cmd, HELIUM, TERRA)
            if 'run' in cmd and 'work' in cmd:
                self.used = True
            return super().__call__(cmd, cwd=cwd, timeout=timeout)
    fake = Gemini()
    assert make(fake).process(*packet())['status'] == 'ready' and fake.used
    writer = next(c for c in fake.calls if 'run' in c and 'work' in c)
    assert '--no-agy-refs' in writer        # 診斷包係不可信文字


def test_missing_tools_fail_the_run_before_any_attempt(tmp_path, monkeypatch):
    # 冇 agy 就永遠夾唔到兩個家族：要報工具失蹤，唔可以扮等額度（真 tool_env，淨係假 which）
    monkeypatch.setattr(worker.shutil, 'which', lambda name: None if name == 'agy' else '/bin/' + name)
    monkeypatch.setenv('PATH', os.environ['PATH'])
    monkeypatch.setattr(worker, 'Worker', lambda *a, **k: pytest.fail('must not start'))
    assert worker.main(['--control', str(tmp_path)]) == 1
    latest = json.loads((tmp_path / 'self_repair/worker-latest.json').read_text())
    assert latest['status'] == 'failed' and latest['reason'] == 'missing tools: agy'


def test_tool_env_finds_homebrew_tools_from_bare_launchd_path(monkeypatch):
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    worker.tool_env()
    assert '/opt/homebrew/bin' in os.environ['PATH'].split(':')


def test_tool_failure_cleanup_survives_an_early_return(env):
    packet, make, _, _ = env
    paths = packet()
    first = make(FakeRunner()).process(*paths)
    root = make(FakeRunner()).root
    worker.atomic_json(root / 'needs_opus' / (first['incident_id'] + '.json'), {'reason': 'codex CLI 唔喺 PATH'})
    assert make(FakeRunner(quota=False)).process(*paths)['status'] == 'no_quota'
    assert make(FakeRunner()).process(*paths)['status'] == 'ready'


def test_silence_without_a_healthy_run_is_never_called_verified(env):
    packet, make, control, _ = env
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    result = make(FakeRunner()).process(*packet())
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    old = lambda job: {'registered': True, 'state': 'succeeded', 'current_run_evidence': True,
                       'started_at': (saved - timedelta(hours=1)).isoformat()}
    ok = lambda text: {'ok': True}
    assert worker.verify_saved(control, [], old, ok, saved + timedelta(hours=30))[0]['status'] == 'saved'
    row = worker.verify_saved(control, [], old, ok, saved + timedelta(days=8))[0]
    assert row['status'] == 'unconfirmed'
    assert (control / 'self_repair/needs_opus' / (result['incident_id'] + '.json')).exists()


def test_interrupted_cleanup_does_not_exempt_the_new_attempt(env):
    packet, make, _, _ = env
    paths = packet()
    first = make(FakeRunner()).process(*paths)
    root = make(FakeRunner()).root
    worker.atomic_json(root / 'worker-state.json', {'attempts': []})      # state 寫咗，但未刪記錄就斷
    worker.atomic_json(root / 'needs_opus' / (first['incident_id'] + '.json'), {'reason': 'codex CLI 唔喺 PATH'})
    assert make(FakeRunner()).process(*paths)['status'] == 'ready'
    assert make(FakeRunner()).process(*paths)['status'] == 'duplicate'


def test_no_fix_requires_clean_worktree(env, monkeypatch):
    packet, make, _, _ = env
    runner = FakeRunner()
    instance = make(runner)
    monkeypatch.setattr(instance, 'delegate_run', lambda *args: 'NO_FIX: 外部來源暫時未開')
    assert instance.process(*packet())['status'] == 'no_fix'


def test_no_fix_rejects_changed_worktree(env, monkeypatch):
    packet, make, _, _ = env
    fake = FakeRunner()
    def runner(cmd, cwd=None, timeout=None):
        if 'status' in cmd and '--porcelain' in cmd:
            return subprocess.CompletedProcess(cmd, 0, ' M file.py\n', '')
        return fake(cmd, cwd=cwd, timeout=timeout)
    instance = make(runner)
    monkeypatch.setattr(instance, 'delegate_run', lambda *args: 'NO_FIX: 已修好')
    result = instance.process(*packet())
    assert result['status'] == 'needs_opus'
    assert 'changed worktree' in result['reason']


def test_plumbing_list_exists_and_never_covers_scoring_or_the_repair_system_itself():
    repo = Path(worker.__file__).resolve().parents[3]
    direct = worker.direct_scoring_dependencies(repo, 'HEAD')
    for name in worker._PLUMBING_PATHS:
        assert (repo / name).is_file() and worker.allowed_path(name), name
        assert name not in direct and not worker._SCORING_NAME.search(name), name
    for name in ('self_repair_worker', 'self_repair_saver', 'notice_intake', 'board_intake', 'release_gate', 'release_approval',
                 'reliability', 'health_sweep', 'tests/test_self_repair_worker', 'tests/test_self_repair_saver',
                 'tests/test_notice_intake', 'tests/test_release_replay'):
        assert not worker.allowed_path(f'.agents/skills/shared_wong_choi/{name}.py')
    assert not worker.allowed_path('.agents/scripts/self_repair.py')


def _git_repo(tmp_path, names):
    def git(*args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()
    git('init', '-q')
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text('x = 1\n')
    git('add', '-A')
    git('commit', '-qm', 'base')
    return git('rev-parse', 'HEAD')


PLUMBING = '.agents/skills/shared_wong_choi/process_runner.py'


@pytest.mark.parametrize('changed, direct, error', [
    (['.agents/skills/nba/nba_minutes.py'], {'.agents/skills/nba/nba_minutes.py'}, worker.ScoringPathError),
    (['README.md', 'tennis-wong-choi/src/tennis_wc/pricing/a.py'], set(), worker.ScoringPathError),
    (['README.md', '.agents/skills/x/odds_table.py'], set(), worker.ScoringPathError),
    (['.agents/skills/au_racing/au_wong_choi_auto/resources/AU_Jockey_Ratings.csv'], set(), worker.ScoringPathError),
    (['README.md', '.agents/skills/au_racing/au_wong_choi_auto/scripts/au_build_jt_ratings.py'], set(), worker.ScoringPathError),
    (['.agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/test_auto_outputs.py'], set(), worker.ScoringPathError),
    (['README.md'], set(), RuntimeError),
    ([PLUMBING, 'README.md'], set(), RuntimeError),
])
def test_scoring_wins_over_ordinary_outside_file(tmp_path, monkeypatch, changed, direct, error):
    base = _git_repo(tmp_path, [*changed, PLUMBING])
    monkeypatch.setattr(worker, 'direct_scoring_dependencies', lambda wt, b: direct)
    for name in changed:
        (tmp_path / name).write_text('x = 2\n')
    with pytest.raises(error) as caught:
        worker.Worker(tmp_path, tmp_path / 'control').changes(tmp_path, base)
    assert type(caught.value) is error


def test_plumbing_edit_is_accepted_but_delete_and_mode_change_are_not(tmp_path, monkeypatch):
    base = _git_repo(tmp_path, [PLUMBING])
    monkeypatch.setattr(worker, 'direct_scoring_dependencies', lambda wt, b: set())
    instance = worker.Worker(tmp_path, tmp_path / 'control')
    path = tmp_path / PLUMBING
    path.write_text('x = 2\n')
    assert instance.changes(tmp_path, base)[0] == [PLUMBING]
    path.chmod(0o755)
    with pytest.raises(RuntimeError, match='delete files or change modes'):
        instance.changes(tmp_path, base)
    path.unlink()
    with pytest.raises(RuntimeError, match='delete files or change modes'):
        instance.changes(tmp_path, base)


def _fail_once(env, **runner):
    packet, make, control, day = env
    paths = packet()
    failed = make(FakeRunner(reviews=('FIX', 'FIX'))).process(*paths)
    assert failed['status'] == 'needs_opus'
    return control / 'self_repair/needs_opus' / (failed['incident_id'] + '.json'), paths


def _tomorrow(env, fake, days=1):
    instance = env[1](fake)
    instance.today = date.fromordinal(env[3].toordinal() + days)
    return instance


def test_failed_repair_gets_one_more_try_next_day_with_the_old_reason(env):
    path, _ = _fail_once(env)
    assert env[1](FakeRunner()).rescue() is None                       # 同日唔再試
    fake = FakeRunner()
    result = _tomorrow(env, fake).rescue()
    assert result['status'] == 'ready' and result['rescue_of'] == path.stem
    prompt = next(c for c in fake.calls if 'work' in c)
    assert 'two repair rounds did not ship' in Path(prompt[prompt.index('--prompt-file') + 1]).read_text()
    assert json.loads(path.read_text())['rescued_on'] == '2026-12-16'
    assert _tomorrow(env, FakeRunner(), 2).rescue() is None            # 一單只再試一次


def test_rescue_skips_saves_in_doubt_and_keeps_the_case_without_quota(env):
    path, _ = _fail_once(env)
    original = json.loads(path.read_text())
    for change in ({'reason': 'save interrupted; outcome requires Opus investigation'}, {'commit_sha': 'c' * 40},
                   {'saving_at': '2026-12-15T01:00:00+00:00', 'reason': 'timed out'}, {'verify_after': {'job': 'x'}}, {'status': 'regressed'}):
        path.write_text(json.dumps({**original, **change}))
        assert _tomorrow(env, FakeRunner()).rescue() is None
    path.write_text(json.dumps(original))
    assert _tomorrow(env, FakeRunner(quota=False)).rescue()['status'] == 'no_quota'
    assert 'rescued_on' not in json.loads(path.read_text())
    assert _tomorrow(env, FakeRunner(), 9).rescue() is None            # 太舊唔再試


def test_failed_rescue_stops_there(env):
    _fail_once(env)
    assert _tomorrow(env, FakeRunner(reviews=('FIX', 'FIX'))).rescue()['status'] == 'needs_opus'
    assert _tomorrow(env, FakeRunner(), 2).rescue() is None


def _day(env, days, fake):
    return _tomorrow(env, fake, days).run_day()


class NoReviewer(FakeRunner):
    def __call__(self, cmd, cwd=None, timeout=None):
        if 'route' in cmd and 'review' in cmd and self.writer:
            return _route(cmd)
        return super().__call__(cmd, cwd, timeout)


def test_scheduled_job_without_a_result_is_picked_up_by_later_daily_runs(env):
    env[0]()
    assert [r['reason'] for r in _day(env, 0, NoReviewer())] == ['no reviewer quota']
    assert [r['status'] for r in _day(env, 1, FakeRunner())] == ['ready']            # 冇再壞過都會返去做
    assert [r['status'] for r in _day(env, 2, FakeRunner())] == ['duplicate']


def test_never_started_job_is_kept_a_week_then_dropped(env):
    env[0]()
    assert [r['status'] for r in _day(env, 0, FakeRunner(quota=False))] == ['no_quota']
    assert _day(env, 7, FakeRunner()) == []
    assert [r['status'] for r in _day(env, 6, FakeRunner())] == ['ready']


def test_backlog_skips_jobs_that_recovered_by_themselves(env, monkeypatch):
    import job_freshness
    _, bundle = env[0]()
    bundle.write_text(json.dumps({**json.loads(bundle.read_text()), 'at': '2026-12-15T09:00:00+11:00'}))
    check = {'current_run_evidence': True, 'state': 'complete', 'started_at': '2026-12-15T21:00:00+11:00'}
    monkeypatch.setattr(job_freshness, 'check', lambda label: check)
    assert _day(env, 1, FakeRunner()) == []
    check['started_at'] = '2026-12-15T08:00:00+11:00'
    assert [r['status'] for r in _day(env, 1, FakeRunner())] == ['ready']


def test_rescue_is_claimed_on_disk_before_work_starts(env, monkeypatch):
    path, _ = _fail_once(env)
    first, second = _tomorrow(env, FakeRunner()), _tomorrow(env, FakeRunner())
    seen = {}

    def repair(*args):
        seen['claimed'] = json.loads(path.read_text())['rescued_on']
        raise KeyboardInterrupt                                       # 停電
    monkeypatch.setattr(first, 'repair', repair)
    with pytest.raises(KeyboardInterrupt):
        first.rescue()
    assert seen['claimed'] == '2026-12-16'
    assert second.rescue() is None
    record = json.loads(path.read_text())
    assert second.process(record['triage'], record['bundle'], rescue_path=path)['status'] == 'skipped_rescue'


def test_rescue_refuses_when_the_same_fault_has_a_later_result(env):
    path, _ = _fail_once(env)
    record = json.loads(path.read_text())
    for folder, status in (('ready', 'ready'), ('ready', 'saving'), ('ready', 'saved'), ('no_fix', 'no_fix')):
        other = env[2] / 'self_repair' / folder / ('2026-12-16-' + 'f' * 20 + '.json')
        other.parent.mkdir(exist_ok=True)
        other.write_text(json.dumps({'fingerprint': record['fingerprint'], 'status': status, 'date': '2026-12-16'}))
        assert _tomorrow(env, FakeRunner()).rescue() is None
        other.unlink()
    assert _tomorrow(env, FakeRunner()).rescue()['status'] == 'ready'


def test_rescue_losing_quota_midway_gets_its_chance_back_but_not_the_same_day(env):
    path, _ = _fail_once(env)
    assert _tomorrow(env, NoReviewer()).rescue()['reason'] == 'no reviewer quota'
    assert _tomorrow(env, FakeRunner()).rescue() is None
    assert _tomorrow(env, FakeRunner(), 2).rescue()['status'] == 'ready'


def test_rescue_skips_recovered_or_overwritten_evidence(env, monkeypatch):
    path, (_, bundle) = _fail_once(env)
    original = bundle.read_text()
    bundle.write_text(json.dumps({'label': 'job', 'cause': {'label': 'job', 'state': 'failed', 'exit': 9, 'error': 'OtherError'}}))
    assert _tomorrow(env, FakeRunner()).rescue() is None                  # 同日另一個故障覆寫咗個包
    assert 'rescued_on' not in json.loads(path.read_text())
    bundle.write_text(original)
    monkeypatch.setattr(worker.Worker, 'recovered', lambda self, b: True)
    assert _tomorrow(env, FakeRunner()).rescue() is None


def test_old_evidence_is_redacted_before_it_reaches_a_model(env):
    path, (_, bundle) = _fail_once(env)
    bundle.write_text(json.dumps({**json.loads(bundle.read_text()), 'stderr_tail': 'token=example123'}))
    path.write_text(json.dumps({**json.loads(path.read_text()), 'writer_reply': 'x --password example123 ' + 'y' * 5990}))
    fake = FakeRunner()
    assert _tomorrow(env, fake).rescue()['status'] == 'ready'
    for cmd in fake.calls:
        if '--prompt-file' in cmd:
            assert 'example123' not in Path(cmd[cmd.index('--prompt-file') + 1]).read_text()


def _notice(env, name, at, error):
    folder = env[2] / 'self_repair' / at[:10]
    folder.mkdir(parents=True, exist_ok=True)
    label = 'notice.' + error
    (folder / (name + '.json')).write_text(json.dumps(
        {'label': label, 'at': at, 'notice_text': '❌ 故障', 'cause': {'label': label, 'state': 'notified', 'exit': None, 'error': error}}))
    (folder / (name + '.triage.json')).write_text(json.dumps({'decision': 'unknown'}))


def _old_and_new(env):
    for n in range(5):
        _notice(env, f'notice-{n}', f'2026-12-14T0{n}:00:00+11:00', f'old{n}')
    env[1](FakeRunner(reviews=('SHIP',) * 9), hour=0).run_day()                      # 凌晨只有舊單
    _notice(env, 'notice-new', '2026-12-15T09:00:00+11:00', 'new')
    _notice(env, 'notice-zboard-x', '2026-12-15T00:00:00+11:00', 'board')


def test_old_cases_cannot_use_up_the_slots_kept_for_todays_new_faults(env):
    _old_and_new(env)
    results = env[1](FakeRunner(reviews=('SHIP',) * 9), hour=11).run_day()
    assert (results[0]['label'], results[0]['status']) == ('notice.new', 'ready')     # 今日新故障行先，而且有位
    assert {r['label']: r['status'] for r in results[1:]} == {
        'notice.old3': 'daily_limit', 'notice.old4': 'daily_limit', 'notice.board': 'daily_limit'}


def test_unused_reserved_slots_go_back_to_old_cases_at_night(env):
    _old_and_new(env)
    results = env[1](FakeRunner(reviews=('SHIP',) * 9), hour=21).run_day()
    assert [r['status'] for r in results].count('ready') == 2                         # 全日上限照舊 5 件
    assert [r['status'] for r in results].count('daily_limit') == 2


def test_recovered_job_is_closed_without_using_a_slot_or_ai(env, monkeypatch):
    import job_freshness
    monkeypatch.setattr(job_freshness, 'check', lambda label: {'state': 'partial', 'registered': True})   # 最新一次係另一個故障
    _, bundle = env[0]()
    bundle.write_text(json.dumps({**json.loads(bundle.read_text()), 'at': '2026-12-15T09:00:00+11:00'}))
    ledger = env[2] / 'self_repair_incidents.jsonl'
    rows = [{'label': 'job', 'event': 'seen', 'ts': '2026-12-15T08:59:00+11:00'},
            {'label': 'job', 'event': 'resolved', 'ts': '2026-12-15T12:00:00+11:00'},
            {'label': 'job', 'event': 'seen', 'ts': '2026-12-15T13:00:00+11:00'}]
    ledger.write_text('\n'.join(map(json.dumps, rows[:2])))
    fake = FakeRunner()
    result = env[1](fake).run_day()[0]
    assert (result['status'], result['recovered'], fake.calls) == ('no_fix', True, [])
    assert not (env[2] / 'self_repair/worker-state.json').exists()
    ledger.write_text('\n'.join(map(json.dumps, rows)))                               # 好返之後又壞 = 照修
    assert env[1](FakeRunner()).run_day()[0]['status'] == 'ready'


def _resolved_job(env, **extra):
    _, bundle = env[0]()
    bundle.write_text(json.dumps({**json.loads(bundle.read_text()), 'at': '2026-12-15T09:00:00+11:00', **extra}))
    (env[2] / 'self_repair_incidents.jsonl').write_text(json.dumps({'label': 'job', 'event': 'resolved', 'ts': '2026-12-15T12:00:00+11:00'}))
    return bundle


def test_recovered_scoring_incident_still_goes_to_kelvin(env):
    _resolved_job(env, stderr_tail='au_racing_engine/scoring.py')
    assert env[1](FakeRunner()).run_day()[0]['status'] == 'needs_kelvin'


def test_recovery_record_does_not_hide_a_later_interrupted_repair(env):
    _resolved_job(env)
    result = env[1](FakeRunner()).run_day()[0]
    assert result['recovered'] and not env[1](FakeRunner()).settled(result['incident_id'].removesuffix('-recovered'))


def test_dormant_run_is_not_a_recovery(env, monkeypatch):
    import job_freshness
    check = {'state': 'dormant', 'registered': True, 'current_run_evidence': True, 'started_at': '2026-12-15T12:00:00+11:00'}
    monkeypatch.setattr(job_freshness, 'check', lambda label: check)
    bundle = _resolved_job(env)
    (env[2] / 'self_repair_incidents.jsonl').unlink()
    assert not env[1](FakeRunner()).recovered(bundle)
    check['state'] = 'succeeded'
    (env[2] / 'self_repair_incidents.jsonl').write_text('')
    assert env[1](FakeRunner()).recovered(bundle)


def test_old_fault_diagnosed_again_today_is_not_new(env):
    _notice(env, 'notice-a', '2026-12-13T09:00:00+11:00', 'same')
    _notice(env, 'notice-b', '2026-12-15T09:00:00+11:00', 'same')
    _notice(env, 'notice-c', '2026-12-15T09:00:00+11:00', 'fresh')
    w, day = env[1](FakeRunner()), env[2] / 'self_repair/2026-12-15'
    assert not w.is_new(day / 'notice-b.triage.json') and w.is_new(day / 'notice-c.triage.json')


def test_yesterdays_recovered_scoring_incident_is_still_reported(env):
    bundle = _resolved_job(env, stderr_tail='au_racing_engine/scoring.py')
    old = env[2] / 'self_repair/2026-12-14'
    old.mkdir(parents=True)
    for path in (bundle, bundle.with_name(bundle.stem + '.triage.json')):
        path.rename(old / path.name)
    assert [r['status'] for r in env[1](FakeRunner()).run_day()] == ['needs_kelvin']
    from datetime import date
    later = env[1](FakeRunner())
    later.today = date(2026, 12, 16)
    assert [r['status'] for r in later.run_day()] == ['duplicate']      # 唔會日日開新單


def test_scoring_evidence_added_later_beats_an_old_no_fix(env):
    triage, bundle = env[0]()
    w = env[1](FakeRunner())
    first = w.process(triage, bundle)
    assert first['status'] != 'needs_kelvin'
    triage.write_text(json.dumps({**json.loads(triage.read_text()), 'root_cause': 'au_racing_engine/scoring.py'}))
    assert w.process(triage, bundle)['status'] == 'needs_kelvin'


def test_older_scoring_evidence_survives_a_newer_recovered_packet(env):
    bundle = _resolved_job(env)
    data, triage = bundle.read_text(), bundle.with_name(bundle.stem + '.triage.json')
    diagnosis = triage.read_text()
    for day, cause in (('2026-12-13', 'au_racing_engine/scoring.py'), ('2026-12-14', 'network')):
        old = env[2] / 'self_repair' / day
        old.mkdir(parents=True)
        (old / bundle.name).write_text(data)
        (old / triage.name).write_text(json.dumps({**json.loads(diagnosis), 'root_cause': cause}))
    bundle.unlink()
    triage.unlink()
    assert [r['status'] for r in env[1](FakeRunner()).run_day()] == ['needs_kelvin', 'duplicate']      # 只報一次


def test_scoring_incident_is_reported_even_when_quota_is_out(env):
    env[0]()
    today = env[2] / 'self_repair/2026-12-15'
    first = next(p for p in today.glob('*.triage.json'))
    data = json.loads(first.with_name(first.name[:-len('.triage.json')] + '.json').read_text())
    diagnosis = json.loads(first.read_text())
    (today / 'zz-scoring.json').write_text(json.dumps({**data, 'label': 'zz-scoring', 'stderr_tail': 'other failure',
                                                      'cause': {**data['cause'], 'label': 'zz-scoring'}}))
    (today / 'zz-scoring.triage.json').write_text(json.dumps(
        {**diagnosis, 'decision': 'opus_review', 'root_cause': 'au_racing_engine/scoring.py'}))
    assert [r['status'] for r in env[1](FakeRunner(quota=False)).run_day()][:2] == ['needs_kelvin', 'no_quota']


@pytest.mark.parametrize('text', ['tennis-wong-choi/src/tennis_wc/model/match.py', 'src/tennis_wc/model/match.py',
                                  'tennis_wc.model.match', 'tennis_wc.pricing.edge'])
def test_tennis_win_probability_code_counts_as_scoring(text):
    assert worker.mentions_scoring({'root_cause': text}, {})


def _next_day_packet_without_triage(env, bundle):
    later = env[2] / 'self_repair/2026-12-16'
    later.mkdir(parents=True)
    (later / bundle.name).write_text(json.dumps({**json.loads(bundle.read_text()), 'stderr_tail': 'au_racing_engine/scoring.py'}))


def test_scoring_evidence_in_a_next_day_packet_without_triage_reaches_kelvin(env):
    """三日內去重：第二日嘅包冇 triage，舊單仍然要認得新證據，冇額度都要報。"""
    _, bundle = env[0]()
    _next_day_packet_without_triage(env, bundle)
    assert [r['status'] for r in _day(env, 1, FakeRunner(quota=False))] == ['needs_kelvin']


def test_scoring_evidence_in_a_next_day_packet_reaches_kelvin_from_an_opus_review_case(env):
    """舊單判咗 opus_review（唔使自動修），第二日先補入分證據：唔可以提早返回 skipped_decision。"""
    triage, bundle = env[0]()
    triage.write_text(json.dumps({**json.loads(triage.read_text()), 'decision': 'opus_review'}))
    _next_day_packet_without_triage(env, bundle)
    assert [r['status'] for r in _day(env, 1, FakeRunner(quota=False))] == ['needs_kelvin']


def test_scoring_evidence_beside_a_broken_triage_still_counts(env):
    """配對診斷損壞，都要睇返份包本身有冇入分證據。"""
    _, bundle = env[0]()
    _next_day_packet_without_triage(env, bundle)
    folder = sorted(p for p in (env[2] / 'self_repair').iterdir() if p.is_dir() and p.name[:2] == '20')[-1]
    packet = next(p for p in folder.glob('*.json') if not p.name.endswith('.triage.json'))
    packet.with_name(packet.stem + '.triage.json').write_text('{broken')
    assert _tomorrow(env, FakeRunner()).scoring_seen(worker.fingerprint(json.loads(packet.read_text())))


def test_case_waiting_for_kelvin_does_not_block_other_rescues(env):
    path, _ = _fail_once(env)
    record = json.loads(path.read_text())
    folder = env[2] / 'self_repair/needs_kelvin'
    folder.mkdir(exist_ok=True)
    (folder / 'same-day.json').write_text(json.dumps({'fingerprint': record['fingerprint'], 'date': record['date']}))
    assert _tomorrow(env, FakeRunner()).rescue() is None


def test_duplicate_first_case_lets_the_next_rescue_run(env, monkeypatch):
    path, _ = _fail_once(env)
    first = path.with_name('2026-12-14-' + '0' * 20 + '.json')
    first.write_text(path.read_text())
    w = _tomorrow(env, FakeRunner())
    monkeypatch.setattr(w, 'rescuable', lambda p: {'triage': str(p), 'bundle': str(p)})
    outcomes = iter([{'status': 'duplicate'}, {'status': 'ready'}])
    monkeypatch.setattr(w, 'process', lambda *args, **kwargs: next(outcomes))
    assert w.rescue()['status'] == 'ready'


class Routes(FakeRunner):
    """逐項派工表自己填；`fail` = 角色 → (退出碼, 錯誤, 失敗前有冇改檔)。"""
    def __init__(self, heavy=(), edit=(), review=(), fail=None, diff=None, **kwargs):
        super().__init__(**kwargs)
        self.table, self.fail, self.diff = {'heavy': heavy, 'edit': edit, 'review': review}, fail or {}, diff

    def ran(self):
        return [c[c.index('run') + 1] for c in self.calls if 'run' in c]

    def __call__(self, cmd, cwd=None, timeout=None):
        if 'route' in cmd:
            self.calls.append(cmd)
            return _route(cmd, *self.table[cmd[cmd.index('route') + 1]])
        if self.diff and '--binary' in cmd:
            self.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, self.diff, '')
        if 'run' in cmd:
            role = cmd[cmd.index('run') + 1]
            if role in self.fail:
                self.calls.append(cmd)
                rc, err, edited = self.fail[role]
                self.diff = 'half-written' if edited else self.diff
                return subprocess.CompletedProcess(cmd, rc, '', err)
            done = super().__call__([{'grunt': 'work', 'chore': 'work', 'b_review': 'review'}.get(x, x) for x in cmd], cwd, timeout)
            self.calls[-1] = cmd
            if role == 'b_review':
                brief, out = (Path(cmd[cmd.index(flag) + 1]) for flag in ('--prompt-file', '--out'))
                out.write_text(out.read_text() + '\n' + brief.read_text().splitlines()[-1])
            return done
        return super().__call__(cmd, cwd=cwd, timeout=timeout)


def _repair(env, fake, name='job'):
    return env[1](fake).process(*env[0](name))


@pytest.mark.parametrize('writers, reviewers, ran', [
    ([HELIUM, TERRA], [ASTRA, SOL, NEON], ['work', 'review']),
    ([HELIUM, TERRA], [NEON], ['grunt', 'b_review']),              # Astra／Sol 冇額度：Gemini 唔開工，由 Terra 寫
    ([TERRA], [ASTRA, SOL, NEON], ['grunt', 'b_review']),
    ([LUNA], [ASTRA, NEON], ['chore', 'b_review']),
    ([TERRA], [ASTRA, SOL], []),                                    # Codex 寫 Codex 審：寧願等
    ([HELIUM], [NEON], []),
    ([('sonnet', 'claude'), ('opus', 'claude')], [ASTRA, SOL, NEON], []),      # Sonnet 冇檔案邊界，唔做寫手
    ([HELIUM], [('agy_opus', 'agy'), ('opus', 'claude'), ('sonnet', 'claude'), ('quick', 'gemini')], []),
    ([HELIUM], [], [])])
def test_writer_only_starts_with_a_reviewer_from_another_family(env, writers, reviewers, ran):
    heavy, edit = [w for w in writers if w != LUNA], [w for w in writers if w == LUNA]
    fake = Routes(heavy=heavy, edit=edit, review=reviewers)
    result = _repair(env, fake)
    assert fake.ran() == ran and result['status'] == ('ready' if ran else 'no_quota')
    if ran:
        assert worker.independent(result) and result['writer'] == ran[0] and result['reviewer'] == ran[1]
    else:      # 冇開工就唔好扣名額、唔好開 worktree
        assert not (env[2] / 'self_repair/worker-state.json').exists() and fake.wt is None


def test_every_run_is_pinned_to_its_company(env):
    for writer in (HELIUM, TERRA, LUNA):
        fake = Routes(heavy=[writer], edit=[writer], review=[ASTRA, NEON])
        assert _repair(env, fake, writer[0])['status'] == 'ready'
        for cmd in (c for c in fake.calls if 'run' in c):
            role = cmd[cmd.index('run') + 1]
            assert cmd[cmd.index('--provider') + 1] == dict([HELIUM, TERRA, LUNA, ASTRA, NEON])[role] and '--no-fallback' in cmd


def test_second_round_counts_the_first_writer(env):
    """第一輪 Gemini 寫、第二輪淨返 Terra：累積 diff 兩個家族都掂過就冇人審得，唔可以照開。"""
    class Switch(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            if self.writer:
                self.table = {'heavy': [TERRA], 'edit': [LUNA], 'review': [ASTRA, SOL, NEON]}
            return super().__call__(cmd, cwd, timeout)
    fake = Switch(heavy=[HELIUM], review=[ASTRA], reviews=('FIX', 'SHIP'))
    result = _repair(env, fake)
    assert result['status'] == 'needs_opus' and result['reason'] == 'no quota for repair'
    assert fake.ran() == ['work', 'review'] and result['writer_families'] == ['gemini']


@pytest.mark.parametrize('rc, edited, ran, status', [
    (1, False, ['work', 'grunt', 'b_review'], 'ready'), (1, True, ['work'], 'needs_opus')])
def test_next_writer_takes_over_only_from_an_untouched_tree(env, rc, edited, ran, status):
    fake = Routes(heavy=[HELIUM, TERRA], review=[ASTRA, NEON], fail={'work': (rc, 'crash', edited)})
    result = _repair(env, fake)
    assert fake.ran() == ran and result['status'] == status
    assert result.get('writer_families') == (['codex'] if status == 'ready' else None)
    briefs = [c[c.index('--prompt-file') + 1] for c in fake.calls if 'run' in c]
    assert len(set(briefs)) == len(ran)      # 後備唔可以冚咗失敗嗰個嘅記錄


def test_luna_can_take_over_in_the_second_round(env):
    """第一輪留低咗改動唔等於今輪寫手改過嘢（覆核第 5 項）。"""
    class Round2(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            if self.writer:
                self.fail = {'grunt': (1, 'dead', False)}
            return super().__call__(cmd, cwd, timeout)
    fake = Round2(heavy=[TERRA], edit=[LUNA], review=[NEON], reviews=('FIX', 'SHIP'))
    assert _repair(env, fake)['status'] == 'ready'
    assert fake.ran() == ['grunt', 'b_review', 'grunt', 'chore', 'b_review']


def test_timed_out_writer_is_never_replaced(env):
    """逾時嗰個可能仲喺背景改檔。"""
    class Slow(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'run' in cmd:
                self.calls.append(cmd)
                raise subprocess.TimeoutExpired('x', 1)
            return super().__call__(cmd, cwd, timeout)
    fake = Slow(heavy=[HELIUM, TERRA], review=[ASTRA, NEON])
    assert _repair(env, fake)['interrupted'] is True and fake.ran() == ['work']


@pytest.mark.parametrize('rc, reason, interrupted', [(3, 'no quota for repair', None), (1, 'command failed (1)', True)])
def test_refused_writer_waits_for_quota_but_a_broken_one_does_not(env, rc, reason, interrupted):
    result = _repair(env, Routes(heavy=[HELIUM], review=[ASTRA], fail={'work': (rc, 'x', False)}))
    assert result['reason'].startswith(reason) and result.get('interrupted') is interrupted


def test_failed_reviewer_is_not_reported_as_missing_quota(env):
    fake = Routes(heavy=[HELIUM], review=[ASTRA], fail={'review': (1, 'crash', False)})
    result = _repair(env, fake)
    assert result['status'] == 'needs_opus' and result['reason'].startswith('command failed (1)') and result['interrupted']
    fake = Routes(heavy=[HELIUM], review=[ASTRA, SOL], fail={'review': (1, 'crash', False), 'review_sol': (3, 'stop', False)})
    result = _repair(env, fake, 'two')      # 第一個崩潰、第二個冇額度：照講崩潰
    assert result['reason'].startswith('command failed (1)') and result['interrupted']
    assert fake.ran() == ['work', 'review', 'review_sol']


def test_one_crash_does_not_stop_the_day_and_counts_towards_the_limit(env):
    """第一個寫手崩潰、第二個冇額度：其他單照做；同一張單最多中斷兩次，之後交人。"""
    class CrashFirst(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'work' in cmd and self.ran().count('work') == 1:
                self.fail = {}
            return super().__call__(cmd, cwd, timeout)
    env[0]('a')
    env[0]('b')
    fail = {'work': (1, 'crash', False), 'grunt': (3, 'stop', False)}
    fake = CrashFirst(heavy=[HELIUM, TERRA], review=[ASTRA, NEON], fail=fail)
    first, second = env[1](fake).run_day()
    assert first['reason'].startswith('command failed (1)') and first['interrupted'] is True
    assert second['status'] == 'ready'
    seen = []
    for later in (1, 2):
        w = env[1](Routes(heavy=[HELIUM, TERRA], review=[ASTRA, NEON], fail=fail))
        w.today = env[3] + timedelta(days=later)
        seen.append(w.process(*env[0]('a'))['interrupted'])
    assert seen == [True, False]


@pytest.mark.parametrize('answer', ['BLOCK', 'SHIP but BLOCK this', 'hmm'])
def test_an_unclear_or_negative_answer_is_never_taken_to_another_reviewer(env, answer):
    fake = Routes(heavy=[HELIUM], review=[ASTRA, SOL], reviews=(answer, 'SHIP'))
    assert _repair(env, fake)['status'] == 'needs_opus' and fake.ran() == ['work', 'review']


def test_neon_gets_the_whole_diff_or_nothing(env):
    diff = 'x' * (worker.GEMINI_DIFF_LIMIT - 1000) + 'THE_END'
    fake = Routes(heavy=[TERRA], review=[NEON], diff=diff)
    assert _repair(env, fake)['status'] == 'ready'
    brief = next(Path(c[c.index('--prompt-file') + 1]).read_text() for c in fake.calls if 'b_review' in c)
    assert diff in brief and 'untracked: tests/test_fix.py' in brief and 'def test_fix(): pass' in brief
    fake = Routes(heavy=[TERRA], review=[NEON], diff='x' * worker.GEMINI_DIFF_LIMIT)
    result = _repair(env, fake, 'big')
    assert result['status'] == 'needs_opus' and 'diff 太大' in result['reason'] and fake.ran() == ['grunt']


def test_neon_must_prove_it_reached_the_end_of_the_diff(env):
    class Truncated(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            done = super().__call__(cmd, cwd, timeout)
            if 'b_review' in cmd:
                Path(cmd[cmd.index('--out') + 1]).write_text('SHIP\nCONTENT_RULES: OK')
            return done
    result = _repair(env, Truncated(heavy=[TERRA], review=[NEON]))
    assert result['status'] == 'needs_opus' and '讀晒' in result['reason']


def test_without_quota_the_day_stops_and_old_cases_are_not_tried(env):
    _fail_once(env)
    env[0]('other')
    fake = Routes(heavy=[HELIUM], review=[NEON])
    w = env[1](fake)
    w.rescue = lambda: pytest.fail('must not rescue')
    assert [r['status'] for r in w.run_day()][-1] == 'no_quota'


def test_one_case_losing_its_reviewer_midway_does_not_stop_the_others(env):
    """第一單 Neon 中途撞額度；派工表仲有 Helium＋Astra，第二單照做得。全部冇晒先停。"""
    class NeonOut(Routes):
        def __call__(self, cmd, cwd=None, timeout=None):
            if 'run' in cmd and 'b_review' in cmd:
                self.table = {'heavy': [HELIUM], 'edit': [], 'review': [ASTRA]}
            return super().__call__(cmd, cwd, timeout)
    from shared_wong_choi import notice_intake
    for name in ('notice-a', 'notice-b'):
        env[0](name)
    fake = NeonOut(heavy=[TERRA], review=[NEON], fail={'b_review': (3, 'stop', False)})
    results = env[1](fake).run_day()
    assert [(r['status'], r.get('reason')) for r in results] == [('needs_opus', 'no reviewer quota'), ('ready', None)]
    assert [p.name for p in notice_intake.unfinished(env[2] / 'self_repair')] == ['notice-a.triage.json']      # 冇額度嗰單留低


def test_worker_reads_the_real_route_output(env, monkeypatch, capsys):
    """真 codex_delegate route：Astra／Sol 用爆、Gemini 有額度 → 要見到 Terra＋Neon 呢個組合。"""
    sys.path.insert(0, str(worker.REPO / '.agents/scripts'))
    import codex_delegate as cd
    monkeypatch.setattr(cd, 'read_limits', lambda: None)
    monkeypatch.setattr(cd, 'gemini_unavailable', lambda: None)
    monkeypatch.setattr(cd, 'gemini_paused_until', lambda *a, **k: None)
    monkeypatch.setattr(cd, 'read_agy_usage', lambda: None)
    monkeypatch.setattr(cd, 'read_colab_usage', lambda *a: None)
    monkeypatch.setattr(cd, 'gemini_catalog', lambda: [])
    monkeypatch.setattr(cd, 'model_catalog', lambda: [])
    monkeypatch.setattr(cd, 'model_is_bad', lambda model: None)
    monkeypatch.setattr(cd, 'over_budget', lambda family, limits: 'over' if family in ('astra', 'sol') else None)

    def runner(cmd, cwd=None, timeout=None):
        rc = cd.main(cmd[2:])
        return subprocess.CompletedProcess(cmd, rc, capsys.readouterr().out, '')
    instance = env[1](runner)
    assert instance.available('heavy')[:2] == [HELIUM, TERRA]
    assert instance.reviewers({'codex'}) == ['b_review'] and instance.reviewers({'gemini'}) == []
    assert instance.pick_writer() == 'grunt' and instance.pick_writer({'gemini'}) is None


@pytest.mark.parametrize('outcomes, status, waiting', [
    ([{'status': 'no_quota'}], 'dormant', 1),
    ([{'status': 'needs_opus', 'reason': 'no reviewer quota'}, {'status': 'ready'}], 'dormant', 1),
    ([{'status': 'ready'}, {'status': 'daily_limit'}], 'succeeded', 0),
    ([{'status': 'no_quota'}, {'status': 'error'}], 'failed', 1)])
def test_the_run_record_says_it_is_waiting_for_quota(tmp_path, monkeypatch, outcomes, status, waiting):
    class Fake:
        def __init__(self, *a, **k): pass
        def run_day(self): return outcomes
    monkeypatch.setattr(worker, 'tool_env', lambda extra=(): [])
    monkeypatch.setattr(worker, 'Worker', Fake)
    assert worker.main(['--control', str(tmp_path)]) == int(status == 'failed')
    latest = json.loads((tmp_path / 'self_repair/worker-latest.json').read_text())
    assert (latest['status'], latest['waiting_quota']) == (status, waiting)
    sys.path.insert(0, str(worker.REPO / '.agents/scripts'))      # 監察兩邊都要識呢個狀態
    import job_freshness
    import self_repair
    assert (status in job_freshness.FAILED_STATES) == (status == 'failed')
    assert status == 'failed' or status in job_freshness.COMPLETED_HEALTHY_STATES
    assert status == 'failed' or status in self_repair.VERIFY_OK_STATES | self_repair.VERIFY_WAIT_STATES


@pytest.fixture
def real(env, tmp_path, monkeypatch):
    """真 codex_delegate 子程序＋假 codex／agy 指令：退出碼、額度檔、模型健康全部行真 code。

    子程序 monkeypatch 唔到，所以經 PYTHONPATH 放 sitecustomize.py：Python 一開就假扮
    _run_agy 嘅 Google 連線預檢成功（只攔 oauth2.googleapis.com），斷網都唔會假失敗（I494）。
    """
    tools, tree, site = tmp_path / 'bin', tmp_path / 'tree', tmp_path / 'site'
    tools.mkdir()
    site.mkdir()
    (site / 'sitecustomize.py').write_text(
        'import socket\n'
        '_real = socket.create_connection\n'
        'class _Fake:\n'
        '    def close(self):\n'
        '        pass\n'
        'def _create_connection(address, *args, **kwargs):\n'
        "    if address[0] == 'oauth2.googleapis.com':\n"
        '        return _Fake()\n'
        '    return _real(address, *args, **kwargs)\n'
        'socket.create_connection = _create_connection\n')
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(filter(None, [str(site), os.environ.get('PYTHONPATH')])))
    subprocess.run(['git', 'init', '-q', str(tree)], check=True)
    subprocess.run(['git', '-C', str(tree), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x'], check=True)
    for key, value in {'HOME': tmp_path / 'home', 'CODEX_HOME': tmp_path / 'home', 'WONGCHOI_CONTROL_STATE_ROOT': tmp_path / 'state',
                       'WC_DELEGATE_ALERTS': '0', 'WC_SKIP_VERSION_CHECK': '1',
                       'PATH': f'{tools}:/usr/bin:/bin'}.items():
        monkeypatch.setenv(key, str(value))
    ran = []

    def make(codex='exit 1', agy='exit 1', models=''):
        for name, body in {'codex': f'[ "$1" = exec ] || exit 1\n{codex}', 'agy': f'[ "$1" = models ] && printf "{models}"\n[ "$1" = -p ] || exit 1\n{agy}'}.items():
            (tools / name).write_text('#!/bin/sh\n' + body + '\n')
            (tools / name).chmod(0o755)

        def runner(cmd, cwd=None, timeout=None):
            if 'run' in cmd:
                ran.append(cmd[cmd.index('run') + 1])
            return worker.invoke(['1' if x == '1800' else x for x in cmd], cwd=cwd, timeout=60)      # 逾時改做一秒
        w = env[1](runner)
        w.delegate = worker.REPO / '.agents/scripts/codex_delegate.py'
        return w
    return make, tree, tmp_path / 'art', ran


@pytest.mark.parametrize('families, cli, ran', [
    ({'codex'}, {'codex': 'exec sleep 30'}, ['grunt']),              # codex_delegate 自己殺
    (set(), {'agy': 'sleep 1.2; exit 1'}, ['work'])])                # agy 自己到 --print-timeout 收工
def test_a_real_delegate_timeout_never_brings_in_another_writer(real, families, cli, ran):
    make, tree, art, seen = real
    with pytest.raises(subprocess.TimeoutExpired):
        make(**cli).write_candidate(families, tree, 'task', art)
    assert seen == ran


def test_a_real_crash_that_marks_models_bad_is_still_a_crash(env, real):
    """連續失敗會令派工表當個模型壞咗；唔可以因此變「冇額度」，下一單亦要照講模型壞。"""
    make, tree, art, ran = real
    w = make()
    for _ in range(2):
        with pytest.raises(RuntimeError, match=r'command failed \(1\)'):
            w.write_candidate({'codex'}, tree, 'task', art)
        with pytest.raises(RuntimeError, match=r'command failed \(1\)'):
            w.review({'gemini'}, tree, 'p', 'd', art.with_name('ROLE-1'))
    assert ran == ['grunt', 'chore', 'review', 'review_sol'] * 2
    result = w.process(*env[0]())
    assert result['status'] == 'error' and '壞' in result['reason']


def test_neon_hitting_429_midway_is_quota_not_a_crash(real):
    make, tree, art, ran = real
    w = make(agy="""echo '{"status": "ERROR", "error": "429 quota exceeded"}'; exit 1""")
    assert w.review({'codex'}, tree, 'p', 'd', art.with_name('ROLE-1')) == (None, '') and ran == ['b_review']


def test_both_gemini_writers_out_of_quota_waits_instead_of_using_codex_with_neon(real):
    """Helium 同 Hydrogen 都 429，真派工表會連 Neon 一齊停，Terra 冇人審，所以要等；模型亦唔算壞。"""
    make, tree, art, ran = real
    w = make(agy="""echo '{"status": "ERROR", "error": "429 quota exceeded"}'; exit 1""",
             models=r'gemini-helium-high\ngemini-4-hydrogen-high\ngemini-4-neon-xhigh\n')
    assert w.pick_writer() == 'work'
    assert w.write_candidate(set(), tree, 'task', art) == (None, '') and ran == ['work']
    assert w.pick_writer() is None and w.pick_writer(sick=True) is None


def test_a_real_writer_crash_hands_over_to_codex_with_neon(real):
    make, tree, art, ran = real
    codex = """while [ "$1" != -o ]; do shift; done; echo done > "$2"; echo '{"type": "turn.completed"}'"""
    w = make(codex=codex)
    assert w.write_candidate(set(), tree, 'task', art) == ('grunt', 'done') and ran == ['work', 'grunt']
    assert w.reviewers({'codex'}) == ['b_review']


def test_repeated_429_never_becomes_a_broken_model(real):
    make, tree, art, ran = real
    w = make(agy="""echo '{"status": "ERROR", "error": "429 quota exceeded"}'; exit 1""")
    for _ in range(3):      # 每次都當冷卻完再撞
        assert w.review({'codex'}, tree, 'p', 'd', art.with_name('ROLE-1')) == (None, '')
        (art.parent / 'state/gemini_quota_neon.json').unlink()
    assert ran == ['b_review'] * 3 and w.reviewers({'codex'}) == ['b_review']


def test_a_broken_route_is_an_error_and_keeps_the_case(env):
    from shared_wong_choi import notice_intake
    packet, make, control, _ = env
    packet('notice-x')
    packet('job')
    fake = lambda cmd, cwd=None, timeout=None: subprocess.CompletedProcess(cmd, 1, '', 'boom')      # noqa: E731
    results = make(fake).run_day()
    assert [r['status'] for r in results] == ['error', 'error']
    assert len(notice_intake.unfinished(control / 'self_repair')) == 1


def test_independence_needs_a_known_family_list():
    for families in ('gemini', ['unknown'], ['codex', 'unknown'], [['codex']], [], None):
        assert not worker.independent({'writer_families': families, 'reviewer': 'b_review'})
    for reviewer in (['b_review'], {}, None):
        assert not worker.independent({'writer_families': ['codex'], 'reviewer': reviewer})
    assert worker.independent({'writer_families': ['codex'], 'reviewer': 'b_review'})


def test_partial_writer_quota_is_not_an_interruption(env):
    fake = Routes(heavy=[HELIUM, TERRA], review=[ASTRA, NEON], fail={'work': (3, '429 quota exceeded', True)})
    result = _repair(env, fake)
    assert fake.ran() == ['work']
    assert result.get('interrupted') is not True
    assert '429' in result['reason']


def test_partial_quota_notice_remains_retryable_next_day(env):
    from shared_wong_choi import notice_intake
    packet, make, control, day = env
    paths = packet('notice-partial')
    fake = Routes(heavy=[HELIUM, TERRA], review=[ASTRA, NEON], fail={'work': (3, '429 quota exceeded', True)})
    w = make(fake)
    result = w.run_day()[0]
    assert notice_intake.waiting_quota(result) and notice_intake.retryable(result)
    assert '429' in result['reason'] and not notice_intake.done_marker(paths[0]).exists()
    w.today = day + timedelta(days=1)
    assert w.process(*paths)['status'] == 'ready'
    assert fake.ran().count('work') == 2


@pytest.mark.parametrize('offset, expected', [(-65, 'saved'), (0, 'saved'), (1, 'regressed'), (31, 'saved'), (None, 'saved')])
def test_old_scheduler_failure_is_not_post_release_recurrence(env, offset, expected):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = datetime(2026, 12, 15, tzinfo=timezone.utc)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    observation = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
                   'at': (saved + timedelta(minutes=30)).isoformat(),
                   'launchctl': {}, 'manifest': {'started_at': (saved + timedelta(minutes=offset)).isoformat() if offset is not None else None}}
    row = worker.verify_saved(control, [observation], lambda job: {}, lambda msg: {'ok': True},
                              saved + timedelta(hours=1))[0]
    assert row['status'] == expected


SYD = timezone(timedelta(hours=11))
_AT = lambda h, m: datetime(2026, 12, 15, h, m, tzinfo=SYD)  # noqa: E731


@pytest.mark.parametrize('manifest, log_mtime, expected', [
    # 純 log job：manifest 只有 approx_end（log 最後寫入 epoch）
    ({'path': '/Users/imac/WongChoiData/Wong Choi NBA Analysis/logs/launchd-warmup-retry.log', 'approx_end': _AT(10, 20).timestamp()},
     _AT(10, 20).timestamp(), 'regressed'),
    ({'path': '/Users/imac/WongChoiData/Wong Choi NBA Analysis/logs/launchd-warmup-retry.log', 'approx_end': _AT(8, 55).timestamp()},
     _AT(8, 55).timestamp(), 'saved'),
    # 新 run 寫 manifest 之前就死：沿用 08:55 舊 manifest，但 log 喺上線後再寫過
    ({'path': '/Users/x/WongChoiData/runs/au_evening/attempt-3.json', 'started_at': _AT(8, 50).isoformat(),
      'completed_at': _AT(8, 55).isoformat()}, _AT(10, 20).timestamp(), 'regressed'),
    # 冇新 run：同一份 08:55 manifest、log 冇再寫
    ({'path': '/Users/x/WongChoiData/runs/au_evening/attempt-3.json', 'started_at': _AT(8, 50).isoformat(),
      'completed_at': _AT(8, 55).isoformat()}, _AT(8, 55).timestamp(), 'saved'),
    # 上線前開始、未完成嘅舊 run 喺上線後繼續寫 log：唔當復發
    ({'path': '/Users/x/WongChoiData/runs/au_evening/attempt-3.json', 'started_at': _AT(9, 50).isoformat(),
      'completed_at': None}, _AT(10, 20).timestamp(), 'saved'),
])
def test_scheduled_recurrence_uses_actual_fault_time(env, manifest, log_mtime, expected):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = _AT(10, 0)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    observation = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
                   'at': _AT(10, 30).isoformat(), 'launchctl': {'loaded': True, 'last_exit': 1},
                   'manifest': manifest, 'log_mtime': log_mtime}
    row = worker.verify_saved(control, [observation], lambda job: {}, lambda msg: {'ok': True}, _AT(10, 31))[0]
    assert row['status'] == expected


def test_known_pre_release_block_can_retry_next_day(env):
    path, _ = _fail_once(env)
    record = json.loads(path.read_text())
    record['reason'] = 'release base advanced before release; retry repair on current main'
    path.write_text(json.dumps(record))
    assert _tomorrow(env, FakeRunner()).rescuable(path) is not None
    result = _tomorrow(env, FakeRunner()).rescue()
    assert result['status'] == 'ready'
    assert result['rescue_of'] == path.stem


def test_recurrence_unfinished_old_run_and_json_fallbacks():
    saved, seen = _AT(10, 0), _AT(10, 30)
    old = {'started_at': _AT(8, 50).isoformat(), 'completed_at': None}
    bundle = {'manifest': old, 'launchctl': {'running': False, 'last_exit': 1},
              'log_mtime': _AT(10, 20).timestamp()}
    assert worker._scheduled_run_after(bundle, saved, seen)
    bundle['launchctl']['running'] = True
    assert not worker._scheduled_run_after(bundle, saved, seen)
    bundle['launchctl']['running'] = False
    bundle['log_mtime'] = _AT(8, 55).timestamp()
    assert not worker._scheduled_run_after(bundle, saved, seen)
    bundle = {'manifest': {'path': 'latest.json'}, 'freshness': {'run_at': _AT(10, 20).isoformat()}}
    assert worker._scheduled_run_after(bundle, saved, seen)
    bundle['freshness']['run_at'] = _AT(8, 55).isoformat()
    assert not worker._scheduled_run_after(bundle, saved, seen)
    bundle['freshness']['run_at'] = None
    bundle['manifest']['mtime'] = _AT(10, 20).timestamp()
    assert worker._scheduled_run_after(bundle, saved, seen)
    bundle['manifest']['mtime'] = seen.timestamp() + 1
    assert not worker._scheduled_run_after(bundle, saved, seen)
    assert worker._scheduled_run_after({'manifest': {'approx_end': _AT(10, 20).timestamp()}}, saved, seen)
    assert worker._scheduled_run_after({'log_mtime': _AT(10, 20).timestamp()}, saved, seen)


def test_completed_only_manifest_recurrence_before_later_success(env):
    packet, make, control, _ = env
    result = make(FakeRunner()).process(*packet())
    saved = _AT(10, 0)
    worker.mark_saved(result['incident_id'], 'a' * 40, saved, control=control)
    completed = _AT(10, 20)
    observation = {'cause': {'label': 'job', 'state': 'failed', 'exit': 1, 'error': 'ValueError'},
                   'at': _AT(10, 30).isoformat(), 'launchctl': {'running': False},
                   'manifest': {'completed_at': completed.isoformat()},
                   'freshness': {'run_at': completed.isoformat(), 'current_run_evidence': True},
                   'log_mtime': completed.timestamp() + 0.01}
    healthy = lambda job: {'state': 'succeeded', 'current_run_evidence': True,
                           'completed_at': (saved + timedelta(hours=25)).isoformat()}
    row = worker.verify_saved(control, [observation], healthy, lambda msg: {'ok': True},
                              saved + timedelta(hours=26))[0]
    assert row['status'] == 'regressed'
    observation['manifest']['completed_at'] = _AT(8, 55).isoformat()
    observation['freshness']['run_at'] = _AT(8, 55).isoformat()
    observation['log_mtime'] = _AT(8, 55).timestamp() + 0.01
    assert not worker._scheduled_run_after(observation, saved, _AT(10, 30))


def test_colab_idle_is_not_successful_work(env, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    import job_freshness
    check = {'state': 'ok', 'registered': True, 'current_run_evidence': True,
             'started_at': '2026-12-15T12:00:00+11:00', 'work_started_at': None}
    monkeypatch.setattr(job_freshness, 'check', lambda label: check)
    bundle = _resolved_job(env, label='central-wong-choi.colab-queue')
    (env[2] / 'self_repair_incidents.jsonl').write_text('')
    worker = env[1](FakeRunner())
    assert not worker.recovered(bundle)
    for old in ('2026-12-15T08:59:59+11:00', '2026-12-15T09:00:00+11:00', 'invalid'):
        check['work_started_at'] = old
        assert not worker.recovered(bundle)
    check['work_started_at'] = '2026-12-15T12:00:00+11:00'
    assert worker.recovered(bundle)
    assert worker.recovered(bundle)
    check['state'] = 'failed'
    assert not worker.recovered(bundle)


def test_old_ineligible_notice_does_not_reach_worker(env, monkeypatch):
    _notice(env, 'notice-old-filtered', '2026-12-14T09:00:00+11:00', 'self_repair_worker')
    folder = env[2] / 'self_repair' / '2026-12-14'
    bundle = folder / 'notice-old-filtered.json'
    data = json.loads(bundle.read_text())
    data['notice_text'] = '❌ 自修出錯'
    bundle.write_text(json.dumps(data))
    w = env[1](FakeRunner())
    result = w.process(folder / 'notice-old-filtered.triage.json', bundle)
    assert result['status'] == 'excluded'
    done = json.loads((folder / 'notice-old-filtered.done').read_text())
    assert done['reason']
    assert w.process(folder / 'notice-old-filtered.triage.json', bundle)['status'] == 'excluded'
