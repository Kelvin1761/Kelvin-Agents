import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'))
from shared_wong_choi import notice_intake as n
from shared_wong_choi import self_repair_worker as worker

NOW = datetime(2026, 12, 23, 19, tzinfo=ZoneInfo('Australia/Sydney'))


def notices(root, rows):
    path = root / 'notices' / (NOW.date().isoformat() + '.jsonl')
    path.parent.mkdir(exist_ok=True)
    path.write_text(''.join(json.dumps({'at': t.isoformat(), 'sender': s, 'status': 'sent', 'text': m}, ensure_ascii=False) + '\n' for t, s, m in rows))


def test_detection_and_fingerprint():
    assert n.is_error('❌ 出錯')
    assert not n.is_error('⚠️ 研究完成')
    assert not n.is_error('❌ 唔使你跟進')
    assert n.fingerprint('job', '錯誤 /2026-12-22/file 123') == n.fingerprint('job', '錯誤 /2026-12-23/file 456')


def test_limit_duplicates_and_bundle(tmp_path):
    rows = [(NOW, 'job', f'❌ 故障 {chr(65+i)}') for i in range(6)]
    rows += [(NOW, 'tell_kelvin', '❌ 人手'), (NOW, 'self_repair_worker', '❌ 自修'),
             (NOW, 'auto_approve_release', '❌ 發佈失敗'), (NOW, 'codex_delegate', '❌ 額度')]
    notices(tmp_path, rows)
    paths = n.intake(tmp_path, NOW)
    assert len(paths) == 4
    assert n.intake(tmp_path, NOW) == []
    bundle = json.loads(Path(paths[0]).read_text())
    assert worker.fingerprint(bundle)
    triage = Path(paths[0]).with_name(Path(paths[0]).stem + '.triage.json')
    w = worker.Worker(control=tmp_path, today=NOW.date(), daily_limit=0)
    assert w.process(triage, paths[0])['status'] == 'daily_limit'
    later = NOW + timedelta(days=7)
    path = tmp_path / 'notices' / (later.date().isoformat() + '.jsonl')
    path.write_text(json.dumps({'at': later.isoformat(), 'sender': 'job', 'text': '❌ 故障 A'}) + '\n')
    assert len(n.intake(tmp_path, later)) == 3              # 順延嘅 2 單＋7 日後重現嘅 1 單


def test_retry_requires_two(tmp_path):
    row = (NOW - timedelta(hours=1), 'job', '⚠️ 排程會自動重試')
    notices(tmp_path, [row])
    assert not n.intake(tmp_path, NOW)
    notices(tmp_path, [row, (NOW, 'job', '⚠️ 排程會自動重試')])
    assert len(n.intake(tmp_path, NOW)) == 1


def test_digest_once(tmp_path, monkeypatch):
    notices(tmp_path, [(NOW, 'job', '❌ 故障')])
    n.intake(tmp_path, NOW)
    import racing_telegram
    calls = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda *a, **kw: calls.append((a, kw)) or {'ok': True, 'status': 'sent'})
    assert n.daily_digest(tmp_path, NOW)
    assert not n.daily_digest(tmp_path, NOW)
    assert len(calls) == 1


def test_digest_covers_job_failures_and_work_finished_the_next_day(tmp_path, monkeypatch):
    import racing_telegram
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    def put(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    put(root / '2026-12-23/hkjc.job.triage.json', {'decision': 'unknown'})          # 今日排程失敗，未處理
    done = {'incident_id': '2026-12-23-' + 'a' * 20, 'status': 'verified', 'label': 'x',
            'bundle': str(root / '2026-12-22/notice-1.json')}                      # 尋日收、今日修好
    put(root / 'ready' / (done['incident_id'] + '.json'), done)
    bad = {'incident_id': '2026-12-23-' + 'b' * 20, 'status': 'regressed', 'label': 'nba.job', 'reason': '重現', 'bundle': 'b'}
    for folder in ('ready', 'needs_opus'):
        put(root / folder / (bad['incident_id'] + '.json'), bad)
    assert n.daily_digest(tmp_path, NOW)
    assert '修好上線 1 件' in sent[0] and '自動修唔到 1 件' in sent[0]
    assert '仲有 1 件' in sent[0] and 'nba.job：重現' in sent[0]
    # 摘要之後先完成嘅，翌日照報；已報過嘅唔重覆
    late = {**done, 'incident_id': '2026-12-23-' + 'c' * 20, 'label': 'late'}
    put(root / 'ready' / (late['incident_id'] + '.json'), late)
    assert n.daily_digest(tmp_path, NOW + timedelta(days=1))
    assert '修好上線 1 件' in sent[1] and 'late' in sent[1] and 'nba.job' not in sent[1]


def test_digest_shows_a_job_that_broke_again_after_recovering(tmp_path, monkeypatch):
    import racing_telegram
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    day, bundle = root / '2026-12-23', root / '2026-12-23/hkjc.job.json'
    day.mkdir(parents=True)
    (root / 'no_fix').mkdir()
    (day / 'hkjc.job.triage.json').write_text(json.dumps({'decision': 'unknown'}))
    ident = '2026-12-23-' + 'a' * 20 + '-recovered'
    (root / 'no_fix' / (ident + '.json')).write_text(json.dumps(
        {'incident_id': ident, 'status': 'no_fix', 'recovered': True, 'bundle': str(bundle), 'bundle_at': 'early'}))
    bundle.write_text(json.dumps({'at': 'late'}))
    assert n.daily_digest(tmp_path, NOW) and '仲有 1 件' in sent[0]
    (root / 'notice-digest-state.json').unlink()
    bundle.write_text(json.dumps({'at': 'early'}))
    assert n.daily_digest(tmp_path, NOW) and '仲有 1 件' not in sent[1]
    (root / 'notice-digest-state.json').unlink()
    bundle.write_text('{broken')      # 一份包損壞，摘要照出
    assert n.daily_digest(tmp_path, NOW) and len(sent) == 3


def test_real_senders_record_primary_only(tmp_path, monkeypatch):
    import racing_telegram
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.setattr(racing_telegram, 'telegram_credentials', lambda: ('t', 'c'))
    monkeypatch.setattr(racing_telegram, 'telegram_targets', lambda audience='primary': ['1'])
    import io
    class Response(io.BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.close()
    monkeypatch.setattr(racing_telegram, '_open_post', lambda *a, **kw: Response(b'{"ok":true}'))
    assert racing_telegram.send_message('❌ 出事', audience='primary')['ok']
    assert racing_telegram.send_message('賽事分析', audience='content')['ok']
    rows = [json.loads(line) for p in (tmp_path / 'notices').glob('*.jsonl') for line in p.read_text().splitlines()]
    assert [r['text'] for r in rows] == ['❌ 出事'] and rows[0]['status'] == 'sent'


def test_empty_repair_worktree_is_removed_but_changes_are_kept(tmp_path):
    import subprocess
    repo = tmp_path / 'repo'
    repo.mkdir()
    def git(*args, cwd=repo):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=cwd, check=True, capture_output=True)
    git('init', '-q')
    (repo / 'a').write_text('1')
    git('add', '.')
    git('commit', '-qm', 'a')
    git('update-ref', 'refs/remotes/origin/main', 'HEAD')
    w = worker.Worker(repo=repo, control=tmp_path / 'c', today=NOW.date())
    for name, dirty in (('empty', False), ('dirty', True)):
        wt = tmp_path / name
        git('worktree', 'add', '-q', '-b', name, str(wt))
        if dirty:
            (wt / 'fix.py').write_text('x')
        w.finish({'incident_id': name, 'worktree': str(wt), 'branch': name}, 'no_fix')
        assert wt.exists() is dirty


def test_overflow_is_carried_until_every_fault_is_opened(tmp_path):
    notices(tmp_path, [(NOW, 'job', f'❌ 故障 {chr(65 + i)}') for i in range(9)])
    counts = [len(n.intake(tmp_path, NOW + timedelta(days=d))) for d in range(4)]
    assert counts == [4, 4, 1, 0]


def test_exhausted_retry_is_taken_immediately(tmp_path):
    notices(tmp_path, [(NOW, 'hk', '⚠️ 約 30 分鐘後自動重試一次')])
    assert not n.intake(tmp_path, NOW)
    notices(tmp_path, [(NOW, 'hk', '❌ 自動重試已用完，需要人工檢查')])
    assert len(n.intake(tmp_path, NOW)) == 1


def test_repeat_notice_after_release_is_a_regression(tmp_path):
    notices(tmp_path, [(NOW - timedelta(hours=5), 'job', '❌ 故障')])
    bundle = json.loads(Path(n.intake(tmp_path, NOW - timedelta(hours=4))[0]).read_text())
    incident = '2026-12-23-' + worker.fingerprint(bundle)[:20]
    worker.atomic_json(tmp_path / 'self_repair/ready' / (incident + '.json'), {
        'incident_id': incident, 'status': 'ready', 'label': bundle['label'], 'fingerprint': worker.fingerprint(bundle)})
    worker.mark_saved(incident, 'a' * 40, NOW - timedelta(hours=3), control=tmp_path)
    notices(tmp_path, [(NOW - timedelta(hours=5), 'job', '❌ 故障'), (NOW - timedelta(hours=1), 'job', '❌ 故障')])
    assert n.intake(tmp_path, NOW) == []
    row = worker.verify_saved(tmp_path, n.observations(tmp_path, NOW)[0], lambda job: {'registered': False},
                              lambda text: {'ok': True}, NOW)[0]
    assert row['status'] == 'regressed'


def test_corrupt_notice_log_blocks_completion_but_keeps_observations(tmp_path):
    notices(tmp_path, [(NOW, 'job', '❌ 故障')])
    with (tmp_path / 'notices' / (NOW.date().isoformat() + '.jsonl')).open('a') as f:
        f.write('{"at": "2026-12\n')
    seen, complete = n.observations(tmp_path, NOW)
    assert len(seen) == 1 and complete is False


def test_stopped_job_that_needs_a_person_is_taken(tmp_path):
    notices(tmp_path, [(NOW, 'punters', '🛑 Punters 段速補數停咗：HTTP 403。唔會自動重試，要人睇。')])
    assert len(n.intake(tmp_path, NOW)) == 1


def test_notice_stays_open_until_it_has_an_outcome(tmp_path, monkeypatch):
    notices(tmp_path, [(NOW, 'job', '❌ 故障 A'), (NOW, 'job', '❌ hkjc_racing_engine/scoring.py 出錯')])
    n.intake(tmp_path, NOW)
    root = tmp_path / 'self_repair'
    def run(days, limit):
        w = worker.Worker(control=tmp_path, today=NOW.date() + timedelta(days=days), daily_limit=limit)
        monkeypatch.setattr(w, 'pick_writer', lambda: 'work')
        monkeypatch.setattr(w, 'repair', lambda result, *a: w.finish(result, 'no_fix', reason='x'))
        return sorted(r['status'] for r in w.run_day())
    assert run(0, 0) == ['daily_limit', 'needs_kelvin']       # 到上限嘅留低；要 Kelvin 決定嘅只問一次
    assert run(1, 0) == ['daily_limit']
    assert run(20, 1) == ['no_fix']                            # 積壓幾耐都唔會漏
    assert run(21, 1) == [] and n.unfinished(root) == []
    assert len(list((root / 'needs_kelvin').glob('*.json'))) == 1


def test_incomplete_notice_rows_block_completion(tmp_path):
    path = tmp_path / 'notices' / (NOW.date().isoformat() + '.jsonl')
    path.parent.mkdir()
    good = {'at': NOW.isoformat(), 'sender': 'job', 'text': '❌ 故障'}
    for bad in ({**good, 'text': ''}, {k: v for k, v in good.items() if k != 'sender'},
                {**good, 'at': NOW.replace(tzinfo=None).isoformat()}):
        path.write_text(json.dumps(good) + '\n' + json.dumps(bad) + '\n')
        seen, complete = n.observations(tmp_path, NOW)
        assert len(seen) == 1 and complete is False


def test_quota_loss_or_crash_mid_repair_is_retried_the_next_day(tmp_path, monkeypatch):
    notices(tmp_path, [(NOW, 'job', '❌ 故障')])
    n.intake(tmp_path, NOW)
    def run(days, repair):
        w = worker.Worker(control=tmp_path, today=NOW.date() + timedelta(days=days))
        monkeypatch.setattr(w, 'pick_writer', lambda: 'work')
        monkeypatch.setattr(w, 'repair', lambda result, *a: repair(w, result))
        return [r['status'] for r in w.run_day()]
    no_quota = lambda w, r: w.finish(r, 'needs_opus', reason='no quota for repair')
    def crash(w, r):
        raise KeyboardInterrupt
    assert run(0, no_quota) == ['needs_opus']
    assert run(0, no_quota) == ['retry_tomorrow']             # 同一日唔會無限重試
    try:
        run(1, crash)
    except KeyboardInterrupt:
        pass
    assert run(1, no_quota) == ['retry_tomorrow']
    assert run(2, lambda w, r: w.finish(r, 'no_fix', reason='已自己好返')) == ['no_fix']
    assert run(3, no_quota) == []


def test_interrupted_or_toolless_repair_retries_daily_but_is_bounded(tmp_path, monkeypatch):
    import subprocess
    notices(tmp_path, [(NOW, 'job', '❌ 故障')])
    n.intake(tmp_path, NOW)
    errors = {0: RuntimeError('agy 唔喺 PATH'), 1: subprocess.TimeoutExpired('codex', 1800),
              2: RuntimeError('command failed (1): usage limit'), 3: RuntimeError('command failed (1): usage limit')}
    def run(day):
        w = worker.Worker(control=tmp_path, today=NOW.date() + timedelta(days=day))
        monkeypatch.setattr(w, 'pick_writer', lambda: 'work')
        def repair(*a):
            raise errors[day]
        monkeypatch.setattr(w, 'repair', repair)
        return [r['status'] for r in w.run_day()]
    for day in range(3):
        assert run(day) == ['needs_opus'] and run(day) == ['retry_tomorrow'], day
    assert run(3) == ['needs_opus']                      # 第三次實際嘗試（工具失蹤嗰次唔計）仍然唔得：當有結果
    assert run(3) == [] and n.unfinished(tmp_path / 'self_repair') == []


def test_no_quota_days_do_not_use_up_the_interruption_limit(tmp_path, monkeypatch):
    import subprocess
    notices(tmp_path, [(NOW, 'job', '❌ 故障')])
    n.intake(tmp_path, NOW)
    def run(day, quota):
        w = worker.Worker(control=tmp_path, today=NOW.date() + timedelta(days=day))
        monkeypatch.setattr(w, 'pick_writer', lambda: 'work')
        def repair(result, *a):
            if not quota:
                return w.finish(result, 'needs_opus', reason='no quota for repair')
            raise subprocess.TimeoutExpired('codex', 1800)
        monkeypatch.setattr(w, 'repair', repair)
        w.run_day()
        return len(n.unfinished(tmp_path / 'self_repair'))
    assert [run(0, False), run(1, False), run(2, True), run(3, True), run(4, True)] == [1, 1, 1, 1, 0]


def test_release_notice_with_error_in_its_title_is_not_a_fault(tmp_path, monkeypatch):
    import types
    from shared_wong_choi import notice_intake, release_manager
    seen = []
    monkeypatch.setattr(release_manager, '_run', lambda repo, *cmd, **kw: seen.append(cmd) or types.SimpleNamespace(stdout='{}'))
    release_manager._notify(Path(__file__).resolve().parents[4], '▶️ 自動發佈 feat: 錯誤通知', dry_run=False)
    sender = seen[0][seen[0].index('--sender') + 1]
    notices(tmp_path, [(NOW, sender, '▶️ 自動發佈 feat: 錯誤通知')])
    assert not notice_intake.intake(tmp_path, NOW)


def test_unreported_kelvin_case_never_expires_and_beats_other_folders(tmp_path):
    for folder in ('needs_opus', 'needs_kelvin'):
        n._atomic(tmp_path / folder / '2026-11-01-aaaa.json', {'incident_id': '2026-11-01-aaaa', 'status': folder})
        n._atomic(tmp_path / folder / f'2026-11-01-{folder}.json', {'incident_id': folder, 'status': folder})
    found = n._incidents(tmp_path, NOW)
    assert set(found) == {'2026-11-01-aaaa', 'needs_kelvin'}
    assert found['2026-11-01-aaaa']['status'] == 'needs_kelvin'


def test_waiting_quota_only_means_every_model_is_out():
    """寫手答覆自己提到 no quota（上游 API 限流）唔係我哋冇額度，唔可以停晒當日其餘故障。"""
    assert n.waiting_quota({'status': 'no_quota'})
    assert n.waiting_quota({'status': 'needs_opus', 'reason': 'no reviewer quota'})
    assert not n.waiting_quota({'status': 'no_fix', 'reason': 'no quota on upstream API'})
    assert not n.waiting_quota({'status': 'needs_opus', 'reason': 'command failed (1): x'})


def test_digest_rechecks_recovered_job(tmp_path, monkeypatch):
    import racing_telegram
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    bundle = root / '2026-12-23/job.json'
    n._atomic(bundle, {'label': 'au-wong-choi.evening-analyse', 'at': (NOW - timedelta(hours=2)).isoformat()})
    incident = {'incident_id': '2026-12-23-abc', 'status': 'needs_opus', 'label': 'au-wong-choi.evening-analyse',
                'bundle': str(bundle), 'bundle_at': (NOW - timedelta(hours=2)).isoformat()}
    n._atomic(root / 'needs_opus/2026-12-23-abc.json', incident)
    import job_freshness
    monkeypatch.setattr(job_freshness, 'check', lambda label: {'registered': True, 'current_run_evidence': True, 'state': 'success', 'started_at': (NOW - timedelta(hours=1)).isoformat(), 'completed_at': (NOW - timedelta(minutes=30)).isoformat()})
    n.daily_digest(tmp_path, NOW)
    assert not sent or '自動修唔到 1 件' not in sent[0]
    state = json.loads((root / 'notice-digest-state.json').read_text())
    assert state['recovered'][incident['incident_id']] == {'bundle_at': incident['bundle_at'], 'completed_at': (NOW - timedelta(minutes=30)).isoformat()}
    n.daily_digest(tmp_path, NOW)
    assert not sent


def test_digest_keeps_failures_when_recovery_is_uncertain(tmp_path, monkeypatch):
    import racing_telegram
    import job_freshness
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    at = NOW - timedelta(hours=2)
    bundle = root / '2026-12-23/job.json'
    n._atomic(bundle, {'label': 'job', 'at': at.isoformat()})
    incident = {'incident_id': '2026-12-23-abc', 'status': 'needs_opus', 'label': 'job',
                'bundle': str(bundle), 'bundle_at': at.isoformat()}
    n._atomic(root / 'needs_opus/2026-12-23-abc.json', incident)
    good = {'registered': True, 'current_run_evidence': True, 'state': 'success',
            'started_at': (at + timedelta(minutes=1)).isoformat(), 'completed_at': NOW.isoformat()}
    for check in ({}, {**good, 'state': 'failed'}, {**good, 'started_at': at.isoformat()},
                  {**good, 'completed_at': (at + timedelta(seconds=1)).isoformat()},
                  {**good, 'completed_at': (NOW + timedelta(seconds=1)).isoformat()}):
        monkeypatch.setattr(job_freshness, 'check', lambda label, check=check: check)
        assert n.daily_digest(tmp_path, NOW)
        assert '自動修唔到 1 件' in sent[-1]
        (root / 'notice-digest-state.json').unlink()
    n._atomic(bundle, {'label': 'job', 'at': NOW.isoformat()})  # bundle overwritten by another incident
    monkeypatch.setattr(job_freshness, 'check', lambda label: good)
    assert n.daily_digest(tmp_path, NOW) and '自動修唔到 1 件' in sent[-1]


def test_digest_recovery_is_stable_for_same_incident_and_time(tmp_path, monkeypatch):
    import racing_telegram
    import job_freshness
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    at = NOW - timedelta(hours=2)
    bundle = root / '2026-12-23/job.json'
    n._atomic(bundle, {'label': 'job', 'at': at.isoformat()})
    item = {'incident_id': '2026-12-23-abc', 'status': 'needs_opus', 'label': 'job', 'bundle': str(bundle), 'bundle_at': at.isoformat()}
    n._atomic(root / 'needs_opus/2026-12-23-abc.json', item)
    check = {'registered': True, 'current_run_evidence': True, 'state': 'success', 'started_at': (at + timedelta(minutes=1)).isoformat(), 'completed_at': NOW.isoformat()}
    monkeypatch.setattr(job_freshness, 'check', lambda label: check)
    assert not n.daily_digest(tmp_path, NOW)
    state_path = root / 'notice-digest-state.json'
    original = json.loads(state_path.read_text())['recovered'][item['incident_id']]
    check['completed_at'] = (NOW + timedelta(days=1)).isoformat()
    assert not n.daily_digest(tmp_path, NOW + timedelta(days=1))
    assert json.loads(state_path.read_text())['recovered'][item['incident_id']] == original
    check['state'] = 'partial'
    assert not n.daily_digest(tmp_path, NOW + timedelta(days=2))
    assert not sent
    item['bundle_at'] = (NOW + timedelta(days=2)).isoformat()
    n._atomic(bundle, {'label': 'job', 'at': item['bundle_at']})
    n._atomic(root / 'needs_opus/2026-12-23-abc.json', item)
    assert n.daily_digest(tmp_path, NOW + timedelta(days=3))
    assert '自動修唔到 1 件' in sent[-1]


def test_digest_does_not_hide_interrupted_save(tmp_path, monkeypatch):
    import racing_telegram
    import job_freshness
    sent = []
    monkeypatch.setattr(racing_telegram, 'send_message', lambda text, **kw: sent.append(text) or {'ok': True, 'status': 'sent'})
    root = tmp_path / 'self_repair'
    at = NOW - timedelta(hours=2)
    bundle = root / '2026-12-23/job.json'
    n._atomic(bundle, {'label': 'job', 'at': at.isoformat()})
    item = {'incident_id': '2026-12-23-abc', 'status': 'needs_opus', 'label': 'job', 'bundle': str(bundle), 'bundle_at': at.isoformat(), 'saving_at': NOW.isoformat(), 'saving_pid': 123, 'reason': 'save interrupted; outcome requires Opus investigation'}
    n._atomic(root / 'needs_opus/2026-12-23-abc.json', item)
    monkeypatch.setattr(job_freshness, 'check', lambda label: {'registered': True, 'current_run_evidence': True, 'state': 'success', 'started_at': (at + timedelta(minutes=1)).isoformat(), 'completed_at': (NOW - timedelta(minutes=1)).isoformat()})
    assert n.daily_digest(tmp_path, NOW)
    assert '自動修唔到 1 件' in sent[-1]


def test_old_pending_is_rechecked_before_opening(tmp_path):
    root = tmp_path / 'self_repair'
    root.mkdir()
    items = [ ('self_repair_worker', '❌ 自修'), ('job', '❌ 唔使你跟進'), ('job', '❌ 真故障') ]
    pending = {n.fingerprint(sender, text): {'at': NOW.isoformat(), 'sender': sender, 'text': text}
               for sender, text in items}
    (root / 'notice-state.json').write_text(json.dumps({'pending': pending}))
    opened = n.intake(tmp_path, NOW)
    assert len(opened) == 1
    assert json.loads(Path(opened[0]).read_text())['notice_text'] == '❌ 真故障'
    rejected = json.loads((root / 'notice-state.json').read_text())['rejected']
    assert len(rejected) == 2 and all(item['reason'] for item in rejected.values())
    assert n.intake(tmp_path, NOW) == []


def test_current_notice_filter_handles_missing_and_conflicting_text():
    assert n.rejection_reason('', '❌ 故障')
    assert n.rejection_reason('job', '')
    assert n.rejection_reason('job', '❌ 故障但唔使你跟進')
    assert n.rejection_reason('job', '❌ 故障') is None
