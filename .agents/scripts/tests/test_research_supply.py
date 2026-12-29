"""研究供應（K220）：一輪原子開齊、凍結副本、正式守門、死機續做、歷史唔重算。守門一律行 colab_queue 正式版本，唔 fake。

注意：pytest 嘅 tmp_path 會帶測試名；測試名唔好有 colab_job.BLOCKED 入面嘅字（例如 holdout、token），否則會因路徑被攔而唔係因內容被攔。
"""
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_queue as cq  # noqa: E402
import research_supply as rs  # noqa: E402

NOW = datetime(2026, 12, 27, 12, tzinfo=ZoneInfo('Australia/Sydney'))
ROWS = {'nba': ('game_id,date,z_rest_x', '401,{0},1'), 'au': ('race_id,date,z_wt_x', '{0}|{0} Randwick Race 1-8|1,{0},1'),
        'tennis': ('match_id,date,tour,z_h2h_n', '9,{0},ATP,1'), 'hkjc': ('unit,date,x', '1,{0},1')}


class Env:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.control = tmp_path / 'WongChoiControl'          # 同生產一樣：呢個路徑會被上傳守門攔
        self.tables = tmp_path / 'tables'
        self.tables.mkdir()
        self.judge = tmp_path / 'judge_src' / 'judge.py'
        self.judge.parent.mkdir()
        self.judge.write_text('import sys\nprint("判決：", sys.argv[1:])\n')
        self.script = self.tables / 'confirm.py'
        self.script.write_text('print(1)\n')
        self.items = []
        self.sent = []

    def csv(self, name, domain='nba', day='2026-11-10', header=None):
        head, row = ROWS[domain]
        path = self.tables / name
        path.write_text((header or head) + '\n' + row.format(day) + '\n')
        return path

    def register(self, ident, dimension, question='unused', domain='nba', inputs=None):
        inputs = inputs or [self.csv(f'{domain}.0.csv', domain)]
        self.items.append(dict(id=ident, kind='confirm', state='registered', domain=domain, dimension=dimension, question=question,
                               script=str(self.script), input=[str(p) for p in inputs], input_sha256={str(p): rs.followup.digest(p) for p in inputs}, judge=str(self.judge), registered='2026-12-27T10:00:00'))
        path = self.control / 'learning/colab_backlog.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'version': 1, 'items': [{'id': 'other-writer', 'state': 'needs_input'}, *self.items]}))

    def run(self):
        return rs.run(self.control, NOW, lambda text: self.sent.append(text) or True)

    @property
    def qroot(self):
        return self.control / 'colab_queue'

    def jobs(self, state='pending'):
        return {p.stem: json.loads(p.read_text()) for p in sorted((self.qroot / state).glob('*.json'))}

    def rounds(self):
        return [r for _, r in rs.rounds(self.control / 'learning/research_supply')]

    def finish(self, state='done'):
        for p in (self.qroot / 'pending').glob('*.json'):
            p.rename(self.qroot / state / p.name)

    def judged(self, rid_index=-1, status='judged'):
        r = self.rounds()[rid_index]
        path = self.qroot / 'judges' / r['judge']['id'] / 'state.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), 'status': status}))


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path)
    # 同生產一樣：隊列根喺 control root 之下；run_once 嘅機位登記檔只會寫入呢個 tmp control
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(e.control))
    return e


def test_opens_whole_round_with_frozen_copies_and_one_judge(env):
    env.register('a', 'rate')
    env.register('b', 'usage')
    assert env.run().startswith('開咗 nba-')
    (r,) = env.rounds()
    assert r['holm'] == 2 and r['opened'] and [t['item'] for t in r['topics']] == ['a', 'b']
    assert all(t['registered'] == '2026-12-27T10:00:00' for t in r['topics'])
    jobs = env.jobs()
    assert sorted(jobs) == [f"{r['id']}-1", f"{r['id']}-2"]
    for t in r['topics']:
        job = jobs[t['job']]
        assert {h['path']: h['sha256'] for h in job['hashes']} == t['sha256']             # 隊列記嘅係凍結副本
        assert all(Path(p).is_relative_to(Path(r['upload_dir'])) for p in t['sha256'])
        assert all((env.control / 'learning/research_supply' / r['id'] / 'files' / sha[:16] / Path(p).name).is_file() for p, sha in t['sha256'].items())
        assert 'wongchoicontrol' not in json.dumps(job['args']).lower()
    state = json.loads((env.qroot / 'judges' / r['judge']['id'] / 'state.json').read_text())
    assert r['judge']['id'] == r['topics'][-1]['job']
    assert state['args'] == ['--holm=2', *(f"{{result:{t['job']}}}" for t in r['topics'])]
    assert len(env.sent) == 1 and '2 題' in env.sent[0]


@pytest.mark.parametrize('domain,column', [('nba', 'z_rest_odds'), ('au', 'z_wt_price'), ('tennis', 'z_h2h_market')])
def test_price_column_is_stopped_by_queue_guard(env, domain, column):
    head = ROWS[domain][0] + ',' + column
    env.register('p', 'rate', domain=domain, inputs=[env.csv(f'{domain}.0.csv', domain, header=head)])
    (env.tables / f'{domain}.0.csv').write_text(head + '\n' + ROWS[domain][1].format('2026-11-10') + ',1\n')
    env.items[0]['input_sha256'] = {p: rs.followup.digest(Path(p)) for p in env.items[0]['input']}
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    with pytest.raises(ValueError, match='正式守門唔收.*column not allowed'):
        env.run()
    assert not env.rounds() and not env.jobs()


@pytest.mark.parametrize('day', ['2026-10-29', '2026-12-05'])          # NBA 留底日、dev 之後
def test_non_dev_date_is_stopped_by_queue_guard(env, day):
    env.register('d', 'rate', inputs=[env.csv('nba.0.csv', day=day)])
    with pytest.raises(ValueError, match='正式守門唔收.*non-dev date'):
        env.run()
    assert not env.rounds() and not env.jobs()


def test_hkjc_without_column_whitelist_is_refused(env):
    env.register('h', 'race_shape', domain='hkjc')
    with pytest.raises(ValueError, match='unknown queue domain'):
        env.run()
    assert not env.rounds()


def test_bad_topic_dropped_good_topic_still_opens(env):
    env.register('good', 'rate')
    env.register('bad', 'usage', inputs=[env.csv('nba.1.csv', day='2026-10-29')])
    assert env.run().startswith('開咗')
    (r,) = env.rounds()
    assert [t['item'] for t in r['topics']] == ['good'] and r['holm'] == 1
    assert 'bad：正式守門唔收' in env.sent[0]


def test_dry_run_writes_nothing(env, monkeypatch, capsys):
    env.register('a', 'rate')
    before = sorted((p, p.stat().st_mtime_ns) for p in env.root.rglob('*'))
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(env.control))
    monkeypatch.setattr(cq, 'notify', lambda text: pytest.fail('dry-run 唔准通知'))
    assert rs.main(['--dry-run']) == 0
    assert '會開 nba 一輪 1 題：a' in capsys.readouterr().out
    assert sorted((p, p.stat().st_mtime_ns) for p in env.root.rglob('*')) == before


def test_crash_after_round_json_resumes_from_frozen_copy(env, monkeypatch):
    env.register('a', 'rate')
    env.register('b', 'usage')
    real = rs.open_round
    monkeypatch.setattr(rs, 'open_round', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        env.run()
    (r,) = env.rounds()
    assert not r['opened'] and not env.jobs()
    # 死機之後原址換 CSV、登記表清空：續做照用凍結副本
    env.csv('nba.0.csv', day='2026-11-11')
    (env.control / 'learning/colab_backlog.json').write_text('{"items": []}')
    monkeypatch.setattr(rs, 'open_round', real)
    assert env.run().startswith('（接返）開咗')
    (r,) = env.rounds()
    assert r['opened'] and {h['path']: h['sha256'] for j in env.jobs().values() for h in j['hashes']} == {
        p: s for t in r['topics'] for p, s in t['sha256'].items()}


def test_crash_between_jobs_resumes_even_after_tick_ran_first_job(env, monkeypatch):
    env.register('a', 'rate')
    env.register('b', 'usage')
    real, calls = cq.Queue.add, []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(self, *a, **k)
    monkeypatch.setattr(cq.Queue, 'add', flaky)
    with pytest.raises(KeyboardInterrupt):
        env.run()
    (r,) = env.rounds()
    first = r['topics'][0]['job']
    assert list(env.jobs()) == [first] and (env.qroot / 'judges' / r['judge']['id']).is_dir()
    env.finish()                                                    # 下一轉 tick 先跑咗第一張
    (env.qroot / 'results' / first / 'attempt-1').mkdir(parents=True)
    (env.qroot / 'results' / first / 'attempt-1' / 'confirm.json').write_text('{}')
    monkeypatch.setattr(cq.Queue, 'add', real)
    assert env.run().startswith('（接返）開咗')
    assert list(env.jobs()) == [r['topics'][1]['job']] and env.rounds()[0]['opened']


def test_registry_change_waits_for_previous_round_to_be_judged(env):
    env.register('a', 'rate')
    env.run()
    env.register('c', 'pace', question='weight')
    assert env.run() == '隊列未空，唔開'
    env.finish()
    assert env.run().startswith('冇未開')                          # 上一輪未判完：同旺財唔開新輪
    env.judged()
    assert env.run().startswith('開咗')
    old, new = env.rounds() if env.rounds()[0]['topics'][0]['item'] == 'a' else env.rounds()[::-1]
    assert [t['item'] for t in new['topics']] == ['c'] and [t['item'] for t in old['topics']] == ['a']


def test_final_failure_ends_round_without_own_reconcile(env):
    env.register('a', 'rate')
    env.run()
    sent = len(env.sent)
    env.finish('failed')                                            # tick 已經通知失敗
    env.register('c', 'pace', question='weight')
    assert env.run().startswith('開咗')
    assert len(env.sent) == sent + 1 and '失敗' not in env.sent[-1]


def test_history_is_never_rehashed(env):
    env.register('a', 'rate')
    env.run()
    env.finish()
    env.judged()
    r = env.rounds()[0]
    for t in r['topics']:
        for p in t['sha256']:
            Path(p).write_text('程式升版或者副本被郁過')
    env.judge.write_text('print("新版判官")\n')
    assert env.run().startswith('冇未開')                          # 已開嘅題目照認，唔報封印失敗


def test_same_question_on_new_data_is_a_new_topic(env):
    env.register('a', 'rate')
    env.run()
    env.finish()
    env.judged()
    assert env.run().startswith('冇未開')
    env.csv('nba.0.csv', day='2026-11-12')                          # 新數據 = 新指紋
    env.items[0]['input_sha256'] = {p: rs.followup.digest(Path(p)) for p in env.items[0]['input']}
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    assert env.run().startswith('開咗')


def test_seed_clues_count_as_opened(env):
    keys = rs.opened_keys(env.control / 'learning/research_supply')
    assert len(keys) == 17 and {k[0] for k in keys} == {'hkjc', 'au', 'nba', 'tennis'}


def test_queue_lock_held_returns_quietly(env):
    env.register('a', 'rate')
    q = cq.Queue(env.qroot)
    with q.lock():
        assert env.run() == '隊列行緊（鎖住），下一轉再試'
    assert env.rounds()[0]['opened'] is None
    assert env.run().startswith('（接返）開咗')


def test_wrapper_runs_supply_after_tick_and_keeps_queue_exit_code():
    text = (Path(rs.__file__).parents[1] / 'skills/central_wong_choi/scripts/run_colab_queue.sh').read_text()
    assert text.count('exec ') == 1 and 'if (( queue_status == 75 )); then exec /bin/zsh' in text
    assert text.index('colab_queue.py" tick || queue_status=$?') < text.index('research_supply.py" || true') < text.index('exit $queue_status')


def test_rejects_original_sensitive_input_and_script(env):
    bad = env.control / 'private.csv'
    bad.parent.mkdir(parents=True)
    bad.write_text('game_id,date,z_rest_x\n401,2026-11-10,1\n')
    env.register('a', 'rate', inputs=[env.csv('ok.csv'), bad])
    with pytest.raises(ValueError, match='正式守門唔收'):
        env.run()
    assert not env.jobs()


def test_invalid_first_group_does_not_block_next(env):
    env.register('bad', 'race_shape', domain='hkjc')
    env.register('good', 'rate')
    assert '開咗 nba-' in env.run()


def test_blank_domain_rejected(env):
    env.register('a', 'rate')
    env.items[0]['domain'] = ''
    (env.tables / 'nba.0.csv').write_text('game_id,date,z_rest_odds\n401,2024-01-01,1\n')
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    with pytest.raises(ValueError):
        env.run()


def test_preview_checks_real_guards(env):
    env.register('a', 'rate', inputs=[env.csv('nba.csv', day='2026-10-29')])
    assert '會開' not in rs.preview(env.control)


def test_failed_open_notification_retried(env):
    env.register('a', 'rate')
    assert rs.run(env.control, NOW, lambda text: False).startswith('開咗')
    r = env.rounds()[0]
    assert r['notified'] is False
    env.sent.clear()
    env.run()
    assert env.sent


def test_seed_matches_historical_confirmation_manifest():
    seed = json.loads(rs.SEED.read_text())
    sums = (Path(rs.__file__).parents[2] / 'docs/experiments/patches/dim_confirm_20261226/SHA256SUMS').read_text().splitlines()
    for batch in seed['batches']:
        if batch['domain'] == 'hkjc':
            continue
        prefix = {'au': 'au/', 'nba': 'nba/', 'tennis': 'tennis2/'}[batch['domain']]
        assert sorted(batch['input_sha256']) == sorted(line.split()[0] for line in sums if line.split()[1].startswith(prefix))


def test_blocked_script_checked_before_any_jobs(env):
    env.register('a', 'rate')
    env.register('b', 'usage')
    bad = env.tables / 'tokenize.py'
    bad.write_text('print(1)')
    env.items[1]['script'] = str(bad)
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    env.run()
    assert len(env.jobs()) == 1 and env.rounds()[0]['holm'] == 1


def test_broken_gzip_and_bad_registry_do_not_block_good(env):
    import gzip
    broken = env.tables / 'broken.csv.gz'
    broken.write_bytes(gzip.compress(b'game_id,date,z_rest_x\n401,2026-11-10,1\n')[:-8])
    env.register('bad', 'bad', inputs=[broken])
    env.register('good', 'good', domain='au')
    env.items.insert(0, {**env.items[0], 'id': 'null', 'script': None})
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    assert '開咗 au-' in env.run()


def test_duplicate_with_bad_judge_does_not_hide_good(env):
    env.register('bad', 'rate')
    env.register('good', 'rate')
    env.items[0]['judge'] = str(env.tables / 'missing.py')
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    assert '開咗' in env.run()
    assert env.rounds()[0]['topics'][0]['item'] == 'good'


def test_script_guard_and_judge_suffix_and_duplicate_names(env, monkeypatch):
    env.register('bad', 'bad')
    env.script.write_text('print("/private/sensitive-root")')
    monkeypatch.setenv('WONGCHOI_DATA_ROOT', '/private/sensitive-root')
    assert '會開' not in rs.preview(env.control)
    env.script.write_text('print(1)')
    env.items[0]['judge'] = str(env.judge.with_suffix('.txt'))
    env.judge.with_suffix('.txt').write_text('print(1)')
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    assert '會開' not in rs.preview(env.control)
    env.items[0]['judge'] = str(env.judge)
    env.items[0]['input'].append(str(env.tables / 'other' / 'nba.0.csv'))
    (env.tables / 'other').mkdir()
    (env.tables / 'other' / 'nba.0.csv').write_text((env.tables / 'nba.0.csv').read_text())
    env.items[0]['input_sha256'] = {p: rs.followup.digest(Path(p)) for p in env.items[0]['input']}
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    assert '上傳檔案名稱重複' in rs.preview(env.control)


def test_upload_copies_can_be_restored_after_crash(env, monkeypatch):
    import shutil
    env.register('a', 'rate')
    real = rs.open_round
    monkeypatch.setattr(rs, 'open_round', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt): env.run()
    r = env.rounds()[0]
    shutil.rmtree(Path(r['upload_dir']))
    monkeypatch.setattr(rs, 'open_round', real)
    assert env.run().startswith('（接返）開咗')


def test_queued_job_restores_missing_upload(env):
    import shutil
    env.register('a', 'rate')
    env.run()
    r = env.rounds()[0]
    job = next(iter(env.jobs().values()))
    shutil.rmtree(r['upload_dir'])
    rs.restore_for_job(env.qroot, job['id'])
    assert cq.hashes(job['args']) == job['hashes']
    rs.restore_for_job(env.qroot, job['id'])
    assert cq.hashes(job['args']) == job['hashes']


def test_queue_tick_restores_missing_upload(env, monkeypatch):
    import shutil
    env.register('a', 'rate')
    env.run()
    r = env.rounds()[0]
    shutil.rmtree(r['upload_dir'])
    q = cq.Queue(env.qroot, clock=lambda: NOW)
    monkeypatch.setattr(cq, 'process_start', lambda pid: 'test')
    monkeypatch.setattr(q, 'usage', lambda: {'balance': 100, 'active': 0})
    monkeypatch.setattr(q, 'sessions', lambda: [])
    def fake_job(args):
        path = Path(args.output[0].partition(':')[2])
        path.write_text('{}')
        args.result_record = {'outputs': [cq.colab_job.inspect_result(path, path.parent)]}
        return 0
    q.job_runner = fake_job
    assert q.run_once() == 0
    assert q.items('done') and not q.items('failed'), (q.items('pending'), q.items('running'), q.items('failed'))


@pytest.mark.parametrize('status, expected', [('judged', False), ('error', False), ('superseded', False), ('waiting', True)])
def test_unfinished_treats_superseded_judge_as_finished(tmp_path, status, expected):
    judge = tmp_path / 'judges' / 'j1'
    judge.mkdir(parents=True)
    (judge / 'state.json').write_text(json.dumps({'status': status}))
    assert rs.unfinished(tmp_path, {'opened': True, 'judge': {'id': 'j1'}, 'topics': []}) is expected


def test_incomplete_csv_does_not_block_another_domain(env):
    bad = env.tables / 'broken.csv'
    bad.write_text('game_id,date,z_rest_x\n"unfinished')
    env.register('bad', 'rate', inputs=[bad])
    env.register('good', 'weight', domain='au')
    assert '開咗 au-' in env.run()


def test_corrupt_archive_is_never_restored(env, monkeypatch):
    import shutil
    env.register('a', 'rate')
    monkeypatch.setattr(rs, 'open_round', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt): env.run()
    r = env.rounds()[0]
    p, sha = next(iter(r['topics'][0]['sha256'].items()))
    (env.control / 'learning/research_supply' / r['id'] / 'files' / sha[:16] / Path(p).name).write_text('changed')
    shutil.rmtree(r['upload_dir'])
    with pytest.raises(ValueError, match='指紋唔符'):
        rs.restore_for_job(env.qroot, r['topics'][0]['job'])


def test_registration_seal_detects_complete_row_truncation(env):
    p = env.csv('nba.csv')
    p.write_text(p.read_text() + '402,2026-11-11,1\n')
    env.register('a', 'rate', inputs=[p])
    env.items[0]['input_sha256'] = {str(p): rs.followup.digest(p)}
    (env.control / 'learning/colab_backlog.json').write_text(json.dumps({'items': env.items}))
    p.write_text('game_id,date,z_rest_x\n401,2026-11-10,1\n')
    assert '會開' not in rs.preview(env.control)


def test_corrupt_deflate_does_not_block_other_domain(env):
    p = env.tables / 'bad.csv.gz'
    p.write_bytes(bytes.fromhex('1f8b08000000000002ff06') + bytes(8))
    env.register('bad', 'rate', inputs=[p])
    env.register('good', 'weight', domain='au')
    assert '開咗 au-' in env.run()


def test_other_add_during_preparation_defers_round(env, monkeypatch):
    env.register('a', 'rate')
    real = rs.groups
    def competing(*args):
        picks = real(*args)
        q = cq.Queue(env.qroot)
        q.add(rs.job_args(env.items[0], 'nba'), 'other', 5, rs.EST_CU, 2, 'other')
        return picks
    monkeypatch.setattr(rs, 'groups', competing)
    assert env.run() == '隊列未空，唔開'
    assert set(env.jobs()) == {'other'} and not env.rounds()[0]['opened']
    env.finish()
    assert env.run().startswith('（接返）開咗')


def test_registration_requires_complete_seal_and_accepts_restored_data(env):
    p = env.csv('nba.csv')
    env.register('a', 'rate', inputs=[p])
    original = p.read_text()
    seal = env.items[0].pop('input_sha256')
    backlog = env.control / 'learning/colab_backlog.json'
    backlog.write_text(json.dumps({'items': env.items}))
    assert '封印缺少或不符' in rs.preview(env.control)
    env.items[0]['input_sha256'] = seal
    backlog.write_text(json.dumps({'items': env.items}))
    p.unlink()
    assert '輸入讀唔到' in rs.preview(env.control)
    p.write_text(original)
    assert '會開 nba' in rs.preview(env.control)
    assert env.run().startswith('開咗')
    assert env.run() == '隊列未空，唔開'


def test_validation_does_not_hold_add_lock(env, monkeypatch):
    import fcntl
    env.register('a', 'rate')
    real = rs.valid
    def checked(*args):
        with (env.qroot / '.add.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_UN)
        return real(*args)
    monkeypatch.setattr(rs, 'valid', checked)
    assert env.run().startswith('開咗')


def test_opened_topic_does_not_read_missing_original(env):
    env.register('a', 'rate')
    env.run()
    env.finish()
    env.judged()
    Path(env.items[0]['input'][0]).unlink()
    assert env.run().startswith('冇未開')


def test_changed_frozen_file_before_commit_is_rejected(env, monkeypatch):
    env.register('a', 'rate')
    real = rs.prepare_round
    def changed(*args):
        result = real(*args)
        name = result[0]['topics'][0]['input'][0]
        Path(name).write_text('changed')
        return result
    monkeypatch.setattr(rs, 'prepare_round', changed)
    with pytest.raises(ValueError, match='開輪前變咗'):
        env.run()
    assert not env.jobs() and not env.rounds()[0]['opened']


def test_supplier_lock_prevents_concurrent_preparation(env):
    import fcntl
    env.register('a', 'rate')
    q = cq.Queue(env.qroot)
    with (q.root / '.supply.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert env.run() == '隊列行緊（鎖住），下一轉再試'
    assert not env.rounds()
    assert env.run().startswith('開咗')


@pytest.mark.parametrize('domain', ('au', 'hkjc', 'nba', 'tennis'))
def test_topic_sources_only_make_drafts(env, domain):
    learning = env.control / 'learning'
    folder = learning / 'dimension_checks' / f'{domain}_daily' / 'r1'
    folder.mkdir(parents=True)
    (learning / 'hypotheses.jsonl').write_text(json.dumps(dict(id='H1', domain=domain, state='watching', title='研究問題', born='2026-12-26')) + '\n')
    (folder / 'pace.json').write_text(json.dumps(dict(job='dim-1', dimension='pace', round='r1', status='candidate',
                                                      passed=['unused'], checks={'unused': {'passes': True}})))
    (learning / 'gap_report.json').write_text(json.dumps({'domains': {domain: {'old_rejects': [{'id': 'EXP-1', 'text': '舊判決'}]}}}))
    for _ in range(2):
        env.run()
        backlog = json.loads((learning / 'colab_backlog.json').read_text())
        assert len(backlog['needs_input']) == 3
        assert not backlog['items'] and not env.jobs()


@pytest.mark.parametrize('domain', ('hkjc', 'au', 'nba', 'tennis'))
def test_sealed_dimension_draft_and_changed_input(env, domain):
    learning = env.control / 'learning'
    d = learning / 'dimension_checks' / f'{domain}_daily' / 'r'
    d.mkdir(parents=True)
    table = env.csv('fixture.csv', domain)
    sha = rs.followup.digest(table)
    cfg = dict(platform=domain, round='r', engine='v', order={'pace': '步速'}, table=str(table.parent),
               files={table.name: sha})
    (d / '_round.json').write_text(json.dumps({'cfg': json.dumps(cfg)}))
    (d / 'pace.json').write_text(json.dumps(dict(job='d1', engine='v', round='r', dimension='pace',
                                  checks={'shape': {'passes': True}}, passed=['shape'], status='candidate')))
    path = learning / 'colab_backlog.json'
    for _ in range(2):
        env.run()
        backlog = json.loads(path.read_text())
        row, = backlog['items']
        assert row['input_sha256'] == {str(table): sha} and row['kind'] == 'confirm' and row['state'] == 'draft'
        assert not backlog['needs_input'] and not env.jobs() and not env.rounds()
    table.write_text('changed')
    env.run()
    backlog = json.loads(path.read_text())
    assert not backlog['items'] and '不符' in backlog['needs_input'][0]['reason']
    cfg['platform'] = 'tennis' if domain == 'nba' else 'nba'
    (d / '_round.json').write_text(json.dumps({'cfg': json.dumps(cfg)}))
    env.run()
    assert '矛盾' in json.loads(path.read_text())['needs_input'][0]['reason']


def test_supplemented_draft_preserves_manual_work(env):
    learning = env.control / 'learning'
    learning.mkdir(parents=True)
    path = learning / 'colab_backlog.json'
    h = dict(id='H1', state='watching', domain='nba', title='線索')
    (learning / 'hypotheses.jsonl').write_text(json.dumps(h))
    env.run()
    data = json.loads(path.read_text())
    row, = data['needs_input']
    csv = env.csv('nba.0.csv')
    row.update(input=[str(csv)], input_sha256={str(csv): rs.followup.digest(csv)}, note='人手補封印')
    data['items'].append({'id': 'manual', 'state': 'idea'})
    path.write_text(json.dumps(data))
    env.run()
    updated = json.loads(path.read_text())
    assert not updated['needs_input']
    assert updated['items'][0] == data['items'][0]
    saved, = updated['items'][1:]
    assert saved['id'] == row['id'] and saved['state'] == 'draft' and saved['note'] == row['note']
    assert not env.jobs()


def test_damaged_round_seal_only_defers_its_draft(env):
    env.register('ready', 'rest')
    learning = env.control / 'learning'
    d = learning / 'dimension_checks' / 'nba_daily' / 'r'
    d.mkdir(parents=True)
    (d / '_round.json').write_text('{')
    (d / 'pace.json').write_text(json.dumps(dict(job='d1', round='r', dimension='pace', status='candidate',
                                                 passed=['shape'], checks={'shape': {'passes': True}})))
    assert env.run().startswith('開咗') and len(env.jobs()) == 1
    (row,) = json.loads((learning / 'colab_backlog.json').read_text())['needs_input']
    assert row['source'] == 'dimension' and '封印' in row['reason']


def test_draft_preview_does_not_write_any_files(env):
    learning = env.control / 'learning'
    learning.mkdir(parents=True)
    (learning / 'hypotheses.jsonl').write_text(json.dumps(dict(id='H1', title='q', domain='nba', state='watching')))
    before = list(learning.iterdir())
    assert '待補 1' in rs.preview(env.control)
    assert list(learning.iterdir()) == before


def test_promoted_topic_wins_over_older_needs_input_row(env):
    learning = env.control / 'learning'
    learning.mkdir(parents=True)
    (learning / 'hypotheses.jsonl').write_text(json.dumps(dict(id='H1', title='q', domain='nba', state='watching')))
    env.run()
    path = learning / 'colab_backlog.json'
    before = json.loads(path.read_text())
    row, = before['needs_input']
    env.register(row['id'], 'rest')
    manual = env.items[0]
    path.write_text(json.dumps({**before, 'items': [manual]}))
    assert env.run().startswith('開咗')
    assert json.loads(path.read_text())['items'] == [manual]
    assert not json.loads(path.read_text())['needs_input']


def test_bad_startup_cannot_freeze_a_round_ahead_of_valid_topic(env):
    env.register('bad', 'rest')
    bad = env.tables / 'bad_cli.py'
    bad.write_text('import argparse\nargparse.ArgumentParser().parse_args()')
    env.items[0]['script'] = str(bad)
    env.register('good', 'usage')
    assert env.run().startswith('開咗')
    (r,) = env.rounds()
    assert [t['item'] for t in r['topics']] == ['good'] and '-f' in str(r['dropped'])


def test_missing_source_seal_cannot_be_replaced_by_its_own_old_draft(env):
    learning = env.control / 'learning'
    learning.mkdir(parents=True)
    csv = env.csv('nba.0.csv')
    row = dict(id='H-f', domain='nba', state='watching', title='q')
    source = learning / 'hypotheses.jsonl'
    source.write_text(json.dumps(dict(row, input=[str(csv)], input_sha256={str(csv): rs.followup.digest(csv)})))
    env.run()
    path = learning / 'colab_backlog.json'
    assert len(json.loads(path.read_text())['items']) == 1
    source.write_text(json.dumps(row))
    for _ in range(2):
        env.run()
        backlog = json.loads(path.read_text())
        assert not backlog['items'] and len(backlog['needs_input']) == 1
