"""研究供應：臨時資料夾＋假隊列（真 colab_followup.register），唔掂真隊列、Colab、Telegram。"""
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

P = Path(__file__).resolve().parents[1] / 'research_supply.py'
spec = importlib.util.spec_from_file_location('research_supply', P)
supply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(supply)
daily = supply.daily
STATES = supply.queue.STATES
SYD = ZoneInfo('Australia/Sydney')
DAY1 = datetime(2026, 12, 26, 10, 5, tzinfo=SYD)
DAY1_LATER = datetime(2026, 12, 26, 10, 35, tzinfo=SYD)
DAY1_T3 = datetime(2026, 12, 26, 11, 5, tzinfo=SYD)
DAY1_T4 = datetime(2026, 12, 26, 11, 35, tzinfo=SYD)
DAY2 = datetime(2026, 12, 27, 10, 5, tzinfo=SYD)
DAY3 = datetime(2026, 12, 28, 10, 5, tzinfo=SYD)
DAY4 = datetime(2026, 12, 29, 10, 5, tzinfo=SYD)
# 三條線索 → 兩張單：第一張 = 1 條（rate unused），第二張 = 2 條；第一張 done 先派第二張。
THREE = {('rate', 'unused'), ('pace', 'weight'), ('minutes', 'shape')}
# 合成輸入表欄位（只要過 load_inputs 白名單同 colab_queue.DOMAIN_COLUMNS；本機唔再跑統計，所以唔使齊遠端全部欄）
COLUMNS = {
    'nba': ['date', 'game_id', 'stat', 'y', 'z_minutes_level', 'z_rate_model', 'z_rate_trend', 'z_rest_home'],
    'tennis': ['date', 'match_id', 'surface', 'tier', 'tour', 'y', 'z_rating_model'],
    'hkjc': ['b1', 'b2', 'date', 'unit', 'x_awt', 'x_dist', 'x_hv', 'y'],
}
ROWS = 40                     # 20 日 × 2 行；行數下限由遠端程式守（見 test_queued_program_keeps_remote_input_guards）
# 冇全域假 preflight：正式 preflight 只行 colab_queue.validate_job（唔跑本機統計），流程測試全部經正式預驗。


class Crash(BaseException):
    """模擬死機：唔係 Exception，逐旺財嘅 except 攔唔到。"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FakeQueue:
    def __init__(self, root):
        self.root = Path(root).resolve()
        for state in STATES:
            (self.root / state).mkdir(parents=True, exist_ok=True)
        self.added = []

    def add(self, args, title, priority, est_cu, max_attempts, ident=None, expected_hashes=None):
        assert set(args) <= set(supply.queue.DEFAULTS) | {'script'}
        for key, default in supply.queue.DEFAULTS.items():
            assert type(args.get(key, default)) is type(default), key
        assert not args.get('allow_unscanned') and not args.get('allow_post_holdout') and args['output'] == ['/content/confirm.json']
        supply.queue.validate_job(args, title, priority, est_cu, max_attempts)
        if any((self.root / s / f'{ident}.json').exists() for s in STATES):
            raise ValueError('duplicate id')
        hashes = [dict(path=p, sha256=sha(Path(p).read_bytes())) for p in [args['script'], *args['input']]]
        if expected_hashes is not None and {h['path']: h['sha256'] for h in hashes} != expected_hashes:
            raise ValueError('input differs from preregistered hashes')
        normalized, _ = supply.queue.validate_job(args, title, priority, est_cu, max_attempts)
        item = dict(id=ident, args=normalized, title=title, hashes=hashes, priority=priority, max_attempts=max_attempts)
        (self.root / 'pending' / f'{ident}.json').write_text(json.dumps(item))
        self.added.append(ident)
        return ident

    def outputs_ok(self, job, record):
        return all(sha(Path(o['path']).read_bytes()) == o['sha256'] for o in record.get('outputs', []))

    def move(self, ident, state):
        src = next(self.root / s / f'{ident}.json' for s in STATES if (self.root / s / f'{ident}.json').exists())
        src.rename(self.root / state / src.name)


def check(delta, se, fake):
    return dict(delta=delta, se=se, lo=delta - 1.96 * se, hi=delta + 1.96 * se,
                p=math.erfc(-delta / se / math.sqrt(2)) / 2, fake_better=fake)


def make_round(env, domain='nba', name='n9', good=frozenset({('rate', 'unused')}), complete=True):
    dims = {'rate': '每分鐘效率', 'pace': '節奏', 'minutes': '上陣時間'} if domain == 'nba' else {'form': '近況', 'serve': '發球'}
    table = env.tmp / f'table-{domain}'
    (table / 'jobs').mkdir(parents=True, exist_ok=True)
    f = table / f'{domain}.0.csv'
    if not f.exists():
        f.write_text('date,y\n2021-01-01,1\n')
    cfg = dict(platform=domain, name=domain, overlay=f'dimension_deep_{domain}.py', round=name, engine='e', alpha=.05,
               last_day='2026-11-30', table=str(table), files={f.name: sha(f.read_bytes())}, order=dims)
    home = daily.folder(env.control, cfg)
    home.mkdir(parents=True)
    daily.seal(home, cfg)
    for i, dim in enumerate(dims):
        if not complete and i == len(dims) - 1:
            break
        ident = f'dim-{name}-{dim}'
        checks = {k: check(-.01, .001, .005) if (dim, k) in good else check(.001, .001, .5) for k in daily.LABELS}
        raw = dict(dimension=dim, rows=20000, nulls=200, checks=checks)
        out = env.q.root / 'results' / ident / 'attempt-1' / 'dimension.json'
        out.parent.mkdir(parents=True)
        out.write_text(json.dumps(raw))
        script = table / 'jobs' / f'{ident}.py'
        script.write_text(f'JOB_DIMENSION = {dim!r}\n' + daily.program(cfg), encoding='utf-8')
        job = dict(id=ident, args=dict(script=str(script), input=[str(f)]),
                   hashes=[dict(path=str(script), sha256=sha(script.read_bytes())), dict(path=str(f), sha256=cfg['files'][f.name])],
                   outputs=[dict(path=str(out), sha256=sha(out.read_bytes()))])
        (env.q.root / 'done' / f'{ident}.json').write_text(json.dumps(job))
        row = {**raw, 'job': ident, 'round': name, 'notified': True,
               'status': 'candidate' if any(g[0] == dim for g in good) else 'no_signal',
               'checks': {k: {**v, 'passes': False} for k, v in checks.items()}}
        (home / f'{dim}.json').write_text(json.dumps(row))
    path = env.tmp / f'round-{domain}-{name}.json'
    path.write_text(json.dumps(cfg, ensure_ascii=False))
    return path, cfg


def make_inputs(env, cfg, domain='nba', alt=''):
    folder = env.tmp / f'confirm-{domain}'
    folder.mkdir(exist_ok=True)
    f = folder / f'{domain}.00.csv'
    columns = sorted(COLUMNS[domain] + ([alt] if alt == 'z_rate_alt' else []))
    values = {'date': '2021-01-01', 'game_id': '123', 'stat': 'PTS'}
    rows = []
    for i in range(ROWS):
        values['date'] = (datetime(2021, 1, 1) + timedelta(days=i % 20)).date().isoformat()
        values['unit'] = values['date']
        values['race_id'] = values['date']
        values['game_id'] = str(100000 + i % 20)
        values['match_id'] = str(100000 + i % 20)
        rows.append(','.join(values.get(c, '1') for c in columns))
    f.write_text(','.join(columns) + '\n' + '\n'.join(rows) + '\n')
    spec = dict(domain=domain, round=cfg['round'], files={str(f): sha(f.read_bytes())}, alt=alt, cutoff='2026-11-30', columns=columns,
                built_commit='a' * 40, scoring=dict(paths=['engine'], sha256=supply.scoring_sha(['engine'], env.repo)))
    target = env.control / 'learning/confirm_inputs' / f'{domain}.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(spec))
    return spec


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / 'repo'
    (repo / 'engine').mkdir(parents=True)
    (repo / 'engine/score.py').write_text('W = 1\n')
    ns = SimpleNamespace(tmp=tmp_path, q=FakeQueue(tmp_path / 'q'), control=tmp_path / 'control', repo=repo, sent=[])
    ns.home = ns.control / 'learning/research_supply'
    ns.batches = ns.home / 'batches'
    ns.ctx = lambda rounds, now=DAY1, send=None: supply.Ctx(ns.control, ns.q, send or (lambda m: ns.sent.append(m) or True), now, rounds, repo)
    return ns


def prereg(env):
    [path] = list(env.batches.glob('*.prereg.json'))
    return json.loads(path.read_text())


def count(env, text):
    return sum(text in m for m in env.sent)


def finish(env, pre, n=0):
    """模擬 Colab 做完第 n 張單（搬去 done）。"""
    env.q.move(pre['jobs'][n]['id'], 'done')


def rewrite_input(env, spec, edit, domain='nba'):
    """改輸入 CSV（edit(欄頭, 行清單)），同步更新登記表指紋，令 load_inputs 照收。"""
    f = Path(next(iter(spec['files'])))
    header, *lines = f.read_text().splitlines()
    columns, rows = header.split(','), [line.split(',') for line in lines]
    edit(columns, rows)
    f.write_text(header + '\n' + '\n'.join(','.join(r) for r in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs' / f'{domain}.json').write_text(json.dumps(spec))


def test_retried_round_job_is_verified(env):
    _, cfg = make_round(env)
    home = daily.folder(env.control, cfg)
    row_path = home / 'rate.json'
    row = json.loads(row_path.read_text())
    old = row['job']
    row['job'] = old + '2'
    row_path.write_text(json.dumps(row))
    (env.q.root / 'done' / (old + '.json')).rename(env.q.root / 'done' / (row['job'] + '.json'))
    checks, _ = supply.read_round(env.control, cfg, env.q)
    assert ('rate', 'unused') in checks
    job_path = env.q.root / 'done' / (row['job'] + '.json')
    job = json.loads(job_path.read_text())
    job['hashes'][0]['sha256'] = '0' * 64
    job_path.write_text(json.dumps(job))
    with pytest.raises(ValueError):
        supply.read_round(env.control, cfg, env.q)


def test_preflight_checks_composed_program_with_formal_validator(tmp_path, monkeypatch):
    # 風險：預驗驗嘅唔係真正會入隊嗰份程式／參數；或者偷偷翻生本機乾跑。
    source = tmp_path / 'nba.00.csv'
    source.write_text('date\n2021-01-01\n')
    spec = {'files': {str(source): sha(source.read_bytes())}, 'alt': '', 'cutoff': '2021-12-31'}
    seen = []
    def fake_validate(args, title, priority, est_cu, max_attempts):
        script = Path(args['script'])
        seen.append((script.read_text(), {k: v for k, v in args.items() if k != 'script'}, script.parent))
    monkeypatch.setattr(supply.queue, 'validate_job', fake_validate)
    supply.preflight('nba', [('rate', 'unused')], spec)
    [(program, args, folder)] = seen
    conf = dict(domain='nba', clues=[['rate', 'unused']], alt='', nulls=supply.confirm.NULLS)
    assert program == supply.confirm.compose('nba', conf)
    expected = supply.queue_args({'domain': 'nba', 'inputs': spec}, {'id': 'x'})
    expected.pop('script')
    assert args == expected                                          # 同正式派單參數一樣（截止日、旺財、輸出）
    assert not folder.exists()                                       # 臨時程式唔留低
    assert not hasattr(supply, 'subprocess')                         # 新設計冇本機乾跑
    monkeypatch.setattr(supply.queue, 'validate_job', lambda *a: (_ for _ in ()).throw(ValueError('domain CSV contains a non-dev date')))
    with pytest.raises(supply.NeedsInput, match='正式隊列預驗失敗：domain CSV contains a non-dev date'):
        supply.preflight('nba', [('rate', 'unused')], spec)


@pytest.mark.parametrize('day, ok', [('2026-11-30', True), ('2026-12-01', False), ('2026-10-29', False)])
def test_formal_preflight_blocks_forbidden_dates(env, day, ok):
    # 用正式 preflight ＋ 正式 colab_queue.validate_job：截止日當日照收（時間邊界），
    # 截止日後一日、NBA 凍結 holdout 日（dev_inventory.NBA_HOLDOUT_DAYS）一律喺寫預先登記之前攔。
    path, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    def move_first_day(columns, rows):
        at = columns.index('date')
        for row in rows:
            if row[at] == '2021-01-01':                              # 成場（同一 game_id）一齊搬，唔會變「跨日」
                row[at] = day
    rewrite_input(env, spec, move_first_day)
    loaded = supply.load_inputs(env.ctx([path]), 'nba', cfg)       # 本機輸入表檢查唔睇 holdout，靠正式預驗
    if ok:
        assert supply.preflight('nba', [('rate', 'unused')], loaded) is None
        assert supply.run(env.ctx([path]))[0] == 'opened' and len(env.q.added) == 1
        return
    messages = []
    for _ in range(2):
        with pytest.raises(supply.NeedsInput, match='正式隊列預驗失敗') as error:
            supply.preflight('nba', [('rate', 'unused')], loaded)
        messages.append(str(error.value))
    assert messages[0] == messages[1]                                # 訊息穩定（唔夾臨時路徑），先可以去重
    status, message = supply.run(env.ctx([path]))
    assert status == 'needs_input' and '正式隊列預驗失敗' in message
    assert env.q.added == [] and not list(env.batches.glob('*.prereg.json'))
    assert not (env.q.root / 'judges').exists() or not list((env.q.root / 'judges').iterdir())
    supply.run(env.ctx([path], DAY2))                                # 翌日重掃：同一個錯唔再出聲
    assert count(env, '正式隊列預驗失敗') == 1 and env.q.added == []


def test_failed_notes_retry_on_next_run(env):
    ctx = env.ctx([], send=lambda _: False)
    ctx.home.mkdir(parents=True)
    ctx.notes.append('日誌讀壞')
    supply.flush_notes(ctx)
    assert json.loads((ctx.home / 'pending_notes.json').read_text())['notes'] == ['日誌讀壞']
    supply.flush_notes(env.ctx([]))
    assert any('日誌讀壞' in msg for msg in env.sent)
    assert json.loads((ctx.home / 'pending_notes.json').read_text())['notes'] == []


def test_holm_direction_and_invalid_shuffle():
    checks = {str(i): {'p': .5, 'delta': -1, 'fake_better': .01} for i in range(40)}
    checks['0']['p'] = .002
    assert supply.candidates({'0': checks['0']}) == ['0']
    assert supply.candidates(checks) == []
    checks['0']['p'] = .001
    checks['0']['fake_better'] = 0
    assert supply.candidates(checks) == []
    checks['0']['fake_better'] = .01
    checks['0']['delta'] = 1
    assert supply.candidates(checks) == []
    checks['0']['delta'] = -1
    assert supply.candidates(checks) == ['0']
    checks.update({f'x{i}': None for i in range(40)})
    assert supply.candidates(checks) == []


def test_replaced_invalid_unqueued_registration_resumes(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    old = prereg(env)
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path], DAY2))[0] == 'waiting'          # 新登記：判官先登記，派第一張
    assert len(env.q.added) == 1 and old['jobs'][0]['id'] not in env.q.added
    state = json.loads((env.batches / f"{old['batch']}.state.json").read_text())
    assert state['closed'] == 'superseded_unqueued'
    [new] = [json.loads(p.read_text()) for p in env.batches.glob('*.prereg.json') if old['batch'] not in p.name]
    finish(env, new)
    assert supply.run(env.ctx([path], DAY3))[0] == 'opened'
    assert env.q.added == [j['id'] for j in new['jobs']]


def test_bad_backlog_still_notifies(env):
    path, _ = make_round(env)
    target = env.control / 'learning/colab_backlog.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"items":null}')
    assert supply.run(env.ctx([path]))[0] == 'needs_input'
    assert count(env, '待辦寫入失敗') == 1


def test_bad_nested_log_kept(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    env.home.mkdir(parents=True)
    (env.home / '2026-12-26.json').write_text('{"domains":{"old":{}}}')
    assert supply.run(env.ctx([path]))[0] == 'opened'
    assert list(env.home.glob('2026-12-26.json.corrupt-*'))


def test_changed_file_at_queue_boundary_rejected(env, monkeypatch):
    path, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    original = env.q.add
    def swap(args, *a, **kw):
        Path(next(iter(spec['files']))).write_text('date,game_id,y\n2021-01-02,123,0\n')
        return original(args, *a, **kw)
    monkeypatch.setattr(env.q, 'add', swap)
    assert supply.run(env.ctx([path]))[0] == 'failed'
    assert not env.q.added


def test_real_queue_checks_preregistered_hash_before_writing(env, monkeypatch):
    q = supply.queue.Queue(env.tmp / 'real-queue')
    monkeypatch.setattr(supply.queue, 'hashes', lambda args: [{'path': '/tmp/input', 'sha256': 'b' * 64}])
    with pytest.raises(ValueError, match='preregistered'):
        q.add({}, 'test', 5, 1, 1, 'test-id', expected_hashes={'/tmp/input': 'a' * 64})
    assert not (q.root / 'pending/test-id.json').exists()


def test_partially_dispatched_batch_cannot_be_superseded(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'job_added' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    assert supply.run(env.ctx([path], DAY2))[0] == 'needs_input'
    assert len(env.q.added) == 1
    assert len(list(env.batches.glob('*.prereg.json'))) == 1


def test_confirmation_downstream_domain_and_verdict(env):
    import colab_next_steps
    folder = env.q.root / 'judges' / 'dim-confirm-nba-123-1'
    folder.mkdir(parents=True)
    (folder / 'state.json').write_text(json.dumps(dict(id=folder.name, status='judged', text='判決：NEEDS（批內 Holm 有線索；跨批 LORD 未核）')))
    [item] = colab_next_steps.collect(env.q.root, env.control / 'learning')
    assert item['domain'] == 'nba' and item['next'] == 'fdr'
    assert '候選' in colab_next_steps.NEXT[item['next']]
    assert colab_next_steps.verdict('判決：NEEDS（批內 Holm 過關只係候選，要總指揮判）') == 'fdr'
    assert '總指揮' in colab_next_steps.message([item | {'meaning': colab_next_steps.template(item)['meaning'], 'next_text': colab_next_steps.NEXT[item['next']]}], 0)


def test_full_dispatch(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    # 按單細排：細單（1 條）先派，clue_ids 跟單嘅次序
    assert [c[:2] for c in pre['clue_ids']] == [['rate', 'unused'], ['minutes', 'shape'], ['pace', 'weight']]
    assert [j['clues'] for j in pre['jobs']] == [[['rate', 'unused']], [['minutes', 'shape'], ['pace', 'weight']]]
    assert {c[2] for c in pre['clue_ids']} == {supply.input_fingerprint(cfg['files'].values())}
    assert pre['method']['judge_sha256'] == sha(supply.JUDGE_SOURCE.read_bytes()) and pre['created'] and pre['note']
    assert all(j['id'].startswith(f"dim-confirm-{pre['batch']}-") for j in pre['jobs'])
    assert env.q.added == [pre['jobs'][0]['id']]                       # 逐張派：只派第一張
    judge = env.q.root / 'judges' / pre['judge']['id']                 # 判官喺第一張單之前已登記
    state = json.loads((judge / 'state.json').read_text())
    assert state['status'] == 'waiting' and state['args'] == pre['judge']['args']
    assert (judge / 'judge.py').read_bytes() == supply.JUDGE_SOURCE.read_bytes()
    assert all(f"{{result:{j['id']}}}/confirm.json" in pre['judge']['args'] for j in pre['jobs'])
    state_path = env.batches / f"{pre['batch']}.state.json"
    assert not state_path.exists() or not json.loads(state_path.read_text()).get('opened')
    assert count(env, '開咗確認') == 0
    assert json.loads((env.home / '2026-12-26.json').read_text())['domains']['nba']['status'] == 'waiting'
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'waiting' and len(env.q.added) == 1   # 第一張未 done：唔派第二張
    finish(env, pre)
    assert supply.run(env.ctx([path], DAY2))[0] == 'opened'
    assert env.q.added == [j['id'] for j in pre['jobs']]
    for n, job in enumerate(pre['jobs']):
        item = json.loads((env.q.root / ('done' if n == 0 else 'pending') / f"{job['id']}.json").read_text())
        assert Path(item['args']['script']).read_text() == supply.confirm.compose('nba', json.loads(job['job_text']))
        assert item['args']['domain'] == 'nba' and item['args']['holdout_after'] == '2026-11-30' and item['args']['timeout'] == supply.TIMEOUT
    batch = json.loads((env.batches / f"{pre['batch']}.state.json").read_text())
    assert batch['opened'] and batch['announced']
    assert count(env, '開咗確認') == 1 and count(env, '要正式引擎重跑再問 Kelvin') == 1
    log = json.loads((env.home / '2026-12-27.json').read_text())
    assert log['domains']['nba']['status'] == 'opened' and log['domains']['nba']['notified']
    supply.run(env.ctx([path], DAY3))                                  # 重跑：唔再派、唔再通知
    assert len(env.q.added) == 2 and len(list(env.batches.glob('*.prereg.json'))) == 1 and count(env, '開咗確認') == 1


def test_first_dispatch_preflights_each_job_once(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    calls = []
    real = supply.preflight
    monkeypatch.setattr(supply, 'preflight', lambda domain, clues, spec: calls.append(tuple(map(tuple, clues))) or real(domain, clues, spec))
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    # 第一次派單已預驗晒全部單（包括未派嗰張），之後唔再重複預驗
    assert sorted(calls) == sorted(tuple(map(tuple, j['clues'])) for j in pre['jobs'])
    supply.run(env.ctx([path], DAY1_LATER))
    finish(env, pre)
    assert supply.run(env.ctx([path], DAY2))[0] == 'opened'
    assert len(calls) == 2


def test_pandas_event_identity_matches_remote_parser(tmp_path):
    pytest.importorskip('pandas')
    source = tmp_path / 'hkjc.00.csv'
    source.write_text('date,unit\n2021-01-01,91\n2021-01-02,91.00000000000001\n')
    with pytest.raises(ValueError, match='跨日'):
        supply.validate_pandas_event_days(tmp_path, 'hkjc', '')
    source.write_text('date,unit\n2021-01-01,91\n2021-01-01,91.00000000000001\n2021-01-02,92\n')
    supply.validate_pandas_event_days(tmp_path, 'hkjc', '')


def test_sealed_judge_runs_on_results(env, capsys):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    c = dict(delta=-.002, se=.0004, lo=-.0028, hi=-.0012, p=1e-6, fake_better=.005)
    args = []
    for job in pre['jobs']:
        folder = env.tmp / 'results' / job['id']
        folder.mkdir(parents=True)
        results = [dict(base='main', dimension=d, question=q, nulls=200, own=dict(c), net=dict(c), parts=[-1.] * 4) for d, q in job['clues']]
        (folder / 'confirm.json').write_text(json.dumps(dict(domain='nba', results=results)))
    for a in pre['judge']['args']:
        for job in pre['jobs']:
            a = a.replace(f"{{result:{job['id']}}}", str(env.tmp / 'results' / job['id']))
        args.append(a)
    copy = env.q.root / 'judges' / pre['judge']['id'] / 'judge.py'   # 封存入判官資料夾嗰份，獨立載入
    loaded = importlib.util.spec_from_file_location('sealed_judge', copy)
    sealed = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(sealed)
    sealed.main(args)
    out = capsys.readouterr().out
    assert '家族 15 題，實際確認 3 條，未派 12 題' in out and '3 條確認：3 條過' in out and '要正式引擎重跑再問 Kelvin' in out


@pytest.mark.parametrize('step', ['prereg_tmp', 'prereg', 'judge_sealed', 'job_added', 'registered', 'opened'])
def test_crash_at_each_step_resumes(env, monkeypatch, step):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)

    fired = []

    def boom(name):                                                   # 只死一次；'opened' 要到派齊嗰轉先到
        if name == step and not fired:
            fired.append(name)
            raise Crash(name)

    def go(now):
        try:
            return supply.run(env.ctx([path], now))[0]
        except Crash:
            return 'crash'
    monkeypatch.setattr(supply, 'checkpoint', boom)
    assert go(DAY1) == ('waiting' if step == 'opened' else 'crash')
    assert go(DAY1_LATER) == 'waiting'                                 # 死機後接返：判官同第一張單都齊，等第一張
    assert len(env.q.added) == 1
    pre = prereg(env)
    finish(env, pre)
    assert go(DAY1_T3) == ('crash' if step == 'opened' else 'opened')
    if step == 'opened':                                               # 標咗 opened 未通知就死：同日下轉補記補通知
        assert go(DAY1_T4) == 'opened'
    assert fired == [step]
    assert env.q.added == [j['id'] for j in pre['jobs']]              # 冇重複派、冇漏派
    assert json.loads((env.q.root / 'judges' / pre['judge']['id'] / 'state.json').read_text())['args'] == pre['judge']['args']
    assert json.loads((env.batches / f"{pre['batch']}.state.json").read_text())['opened']
    assert not list(env.batches.glob('.*.tmp'))
    assert count(env, '開咗確認') == 1
    supply.run(env.ctx([path], DAY2))
    assert len(env.q.added) == 2 and len(list(env.batches.glob('*.prereg.json'))) == 1 and count(env, '開咗確認') == 1


def test_resume_refuses_changed_judge(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'prereg' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    fake = env.tmp / 'changed_judge.py'
    fake.write_text('print(1)\n')
    monkeypatch.setattr(supply, 'JUDGE_SOURCE', fake)
    status, _ = supply.run(env.ctx([path], DAY1_LATER))
    assert status == 'failed' and env.q.added == [] and count(env, '判官程式喺預先登記之後改咗') == 1


def test_renamed_round_is_not_reopened(env):
    path, cfg = make_round(env, name='n9')
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    assert len(env.q.added) == 1
    path2, cfg2 = make_round(env, name='n9-renamed')                  # 同一批資料、同一結果，只係改輪名
    make_inputs(env, cfg2)
    status, message = supply.run(env.ctx([path2], DAY2))
    assert status == 'no_clue' and '冇未開嘅' in message and len(env.q.added) == 1


def test_seed_marks_exp_20261226_10_as_opened(env):
    old = importlib.util.spec_from_file_location('exp10_judge', supply.REPO / 'docs/experiments/patches/dim_confirm_20261226/judge.py')
    judge = importlib.util.module_from_spec(old)
    old.loader.exec_module(judge)
    seed = json.loads(supply.SEED.read_text())
    assert {(b['domain'], d, q) for b in seed['batches'] for d, q in b['clues']} == judge.CLUES
    opened = supply.opened_set(env.ctx([]))
    for batch in seed['batches']:
        domain = batch['domain']
        fp = supply.input_fingerprint(batch['input_sha256'])
        assert {(domain, d, q, fp) for d, q in batch['clues']} <= opened
        assert all((domain, d, q, supply.input_fingerprint(['0' * 64])) not in opened for d, q in batch['clues'])



def test_broken_domain_does_not_block_others(env):
    good, cfg = make_round(env)
    make_inputs(env, cfg)
    broken = env.tmp / 'broken.json'
    broken.write_text('{not json')
    tennis, _ = make_round(env, domain='tennis', good=frozenset({('form', 'unused')}))
    (daily.folder(env.control, json.loads(tennis.read_text())) / '_round.json').unlink()     # 封印冇咗 = 指紋對唔到
    status, _ = supply.run(env.ctx([broken, tennis, good]))
    assert status == 'failed' and len(env.q.added) == 1
    log = json.loads((env.home / '2026-12-26.json').read_text())['domains']
    assert (log['nba']['status'], log['tennis']['status'], log['broken']['status']) == ('opened', 'failed', 'failed')
    assert count(env, '研究供應失敗 tennis') == 1 and count(env, '研究供應失敗 broken') == 1
    supply.run(env.ctx([broken, tennis, good], DAY1_LATER))           # failed 下轉再試，但同一個錯唔再出聲
    assert count(env, '研究供應失敗 tennis') == 1 and count(env, '研究供應失敗 broken') == 1 and len(env.q.added) == 1


def test_round_fingerprints_are_checked(env):
    path, cfg = make_round(env)
    done = env.q.root / 'done' / 'dim-n9-rate.json'
    job = json.loads(done.read_text())
    job['hashes'][0]['sha256'] = '0' * 64                             # 實際跑嘅程式唔係輪次程式
    done.write_text(json.dumps(job))
    status, message = supply.run(env.ctx([path]))
    assert status == 'failed' and '實際跑嘅程式' in message and env.q.added == []


def test_incomplete_round_is_silent(env):
    path, cfg = make_round(env, complete=False)
    make_inputs(env, cfg)
    status, message = supply.run(env.ctx([path]))
    assert status == 'no_clue' and '未行完' in message and env.sent == [] and env.q.added == []


def test_scan_only_first_run_of_day(env, monkeypatch):
    path, _ = make_round(env, good=frozenset())
    calls = []
    real = supply.read_round
    monkeypatch.setattr(supply, 'read_round', lambda *a: calls.append(1) or real(*a))
    supply.run(env.ctx([path]))
    supply.run(env.ctx([path], DAY1_LATER))
    assert len(calls) == 1
    supply.run(env.ctx([path], DAY2))
    assert len(calls) == 2 and env.sent == []


def test_inputs_missing_or_invalid_need_input_once(env):
    path, cfg = make_round(env)
    status, message = supply.run(env.ctx([path]))
    assert status == 'needs_input' and '冇現行底輸入表' in message and env.q.added == []
    backlog = json.loads((env.control / 'learning/colab_backlog.json').read_text())
    assert [(x['id'], x['state']) for x in backlog['items']] == [('research-supply-inputs-nba', 'needs_input')]
    supply.run(env.ctx([path], DAY2))
    assert count(env, '冇現行底輸入表') == 1                           # 同一個問題只出聲一次
    make_inputs(env, cfg)
    (env.repo / 'engine/score.py').write_text('W = 2\n')               # 正式評分改咗：輸入表失效
    assert supply.run(env.ctx([path], DAY3))[0] == 'needs_input' and count(env, '正式評分版本改咗') == 1
    spec = make_inputs(env, cfg)
    Path(next(iter(spec['files']))).write_text('date,y\n2021-01-02,0\n')  # 檔案變咗：指紋唔啱
    assert supply.run(env.ctx([path], DAY4))[0] == 'needs_input' and count(env, '指紋唔啱') == 1
    assert env.q.added == [] and not list(env.batches.glob('*.prereg.json'))
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path], datetime(2026, 12, 30, 10, 5, tzinfo=SYD)))[0] == 'opened'
    backlog = json.loads((env.control / 'learning/colab_backlog.json').read_text())
    assert backlog['items'][0]['state'] == 'done'


def test_backlog_keeps_other_writers_items(env):
    path, _ = make_round(env)
    target = env.control / 'learning/colab_backlog.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({'version': 1, 'items': [{'id': 'someone-else', 'state': 'coding'}]}))
    supply.run(env.ctx([path]))
    assert [x['id'] for x in json.loads(target.read_text())['items']] == ['someone-else', 'research-supply-inputs-nba']


@pytest.mark.parametrize('damage', ['csv', 'scoring'])
def test_resume_invalid_inputs_are_recorded_as_needs_input(env, monkeypatch, damage):
    path, cfg = make_round(env, good=THREE)
    spec = make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda step: (_ for _ in ()).throw(Crash()) if step == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    monkeypatch.setattr(supply, 'checkpoint', lambda step: None)
    if damage == 'csv':
        Path(next(iter(spec['files']))).write_text('changed\n')
    else:
        (env.repo / 'engine/score.py').unlink()
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    assert any(x['id'] == 'research-supply-inputs-nba' and x['state'] == 'needs_input' for x in items)
    assert not env.q.added


def test_design_backlog_retains_clues_from_different_rounds(env):
    first, _ = make_round(env, name='first', good=frozenset({('rate', 'venue')}))
    supply.run(env.ctx([first]))
    second, _ = make_round(env, name='second', good=frozenset({('minutes', 'interaction')}))
    supply.run(env.ctx([second], DAY2))
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    notes = ' '.join(x.get('note', '') for x in items if x.get('state') == 'needs_input')
    assert all(s in notes for s in ('rate', 'venue', 'minutes', 'interaction'))


def test_reconcile_rejects_tampered_prereg_before_recording_failure(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    target = env.batches / f"{pre['batch']}.prereg.json"
    pre['jobs'][0]['id'] = 'unrelated-failed-job'
    target.write_text(json.dumps(pre))
    (env.q.root / 'failed' / 'unrelated-failed-job.json').write_text('{}')
    supply.reconcile(env.ctx([path], DAY2))
    state = json.loads((env.batches / f"{pre['batch']}.state.json").read_text())
    assert not state.get('unjudgeable')


def test_unjudgeable_batch_is_not_announced_as_opened(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path], send=lambda message: False))
    pre = prereg(env)
    env.q.move(pre['jobs'][0]['id'], 'failed')
    supply.run(env.ctx([path], DAY2))
    assert count(env, '未能判') == 1
    assert count(env, '開咗確認') == 0


def test_fixed_round_config_clears_old_filename_failure(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    original = path.read_text()
    path.write_text('{')
    assert supply.run(env.ctx([path]))[0] == 'failed'
    path.write_text(original)
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'opened'


def test_preview_reports_corrupt_state_and_design_clues(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    (env.batches / f"{pre['batch']}.state.json").write_text('{')
    result = supply.preview(env.ctx([path], DAY2))
    assert '失敗' in result or '損壞' in result


@pytest.mark.parametrize('mutate, reason', [
    (lambda s: s.update(round='other'), '對應輪次'),
    (lambda s: s.update(built_commit='abc'), 'built_commit'),
    (lambda s: s.update(cutoff='2027-01-01'), '截止日'),
    (lambda s: s.update(cutoff='2026-02-31'), '截止日'),
    (lambda s: s.pop('scoring'), '欄位唔啱'),
    (lambda s: s.update(files={'relative/nba.00.csv': 'a' * 64}), '絕對路徑'),
])
def test_input_table_validation(env, mutate, reason):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    mutate(spec)
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match=reason):
        supply.load_inputs(env.ctx([]), 'nba', cfg)


def test_au_needs_mix_base(env):
    cfg = dict(round='a9', last_day='2026-11-23')
    target = env.control / 'learning/confirm_inputs/au.json'
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(dict(domain='au', round='a9', files={}, alt='', cutoff='2026-11-23', built_commit='a' * 40, columns=['date'],
                                      scoring=dict(paths=['engine'], sha256='0' * 64))))
    with pytest.raises(supply.NeedsInput, match='aumix'):
        supply.load_inputs(env.ctx([]), 'au', cfg)


def test_failed_job_marks_batch_unjudgeable_once(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    env.q.move(pre['jobs'][0]['id'], 'failed')
    supply.run(env.ctx([path], DAY1_LATER, send=lambda m: False))     # 送唔到：下轉再送
    state = json.loads((env.batches / f"{pre['batch']}.state.json").read_text())
    assert state['unjudgeable'] == [pre['jobs'][0]['id']] and not state.get('closed')
    supply.run(env.ctx([path], DAY1_LATER))
    supply.run(env.ctx([path], DAY2))
    assert count(env, '未能判') == 1
    state = json.loads((env.batches / f"{pre['batch']}.state.json").read_text())
    assert state['closed'] == 'unjudgeable'


def test_failed_batch_preserves_error_and_does_not_block_new_input(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    ident = pre['jobs'][0]['id']
    job_path = env.q.root / 'pending' / f'{ident}.json'
    job = json.loads(job_path.read_text())
    job['error'] = 'remote: missing feature z_rate_model'
    job_path.write_text(json.dumps(job))
    env.q.move(ident, 'failed')
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    assert any(pre['batch'] in item.get('note', '') and 'missing feature z_rate_model' in item['note'] for item in items)
    assert count(env, '未能判') == 1
    table = Path(cfg['table']) / next(iter(cfg['files']))
    table.write_text('date,y\n2021-01-01,2\n')
    new_path, new_cfg = make_round(env, name='n10', good=THREE)
    make_inputs(env, new_cfg)
    assert supply.run(env.ctx([new_path], DAY2))[0] == 'waiting'
    assert len(env.q.added) == 2
    assert count(env, '未能判') == 1


def test_corrupt_logs_are_kept_and_reported(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    env.home.mkdir(parents=True)
    (env.home / '2026-12-26.json').write_text('{broken')
    (env.home / 'alerts.json').write_text('[1, 2')
    status, _ = supply.run(env.ctx([path]))
    assert status == 'opened'
    kept = list(env.home.glob('2026-12-26.json.corrupt-*'))
    assert len(kept) == 1 and kept[0].read_text() == '{broken'
    assert len(list(env.home.glob('alerts.json.corrupt-*'))) == 1
    assert json.loads((env.home / '2026-12-26.json').read_text())['domains']['nba']['status'] == 'opened'
    assert count(env, '讀壞咗') == 2


def test_unexpected_crash_reports_without_reading_logs(env, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(env.control))
    monkeypatch.setattr(supply, 'SEED', env.tmp / 'missing-seed.json')
    monkeypatch.setattr(supply, 'datetime', SimpleNamespace(now=lambda tz: DAY1))
    monkeypatch.setattr(supply.queue, 'Queue', lambda root: env.q)
    monkeypatch.setattr(daily, 'ROUNDS', ())
    sent = []
    monkeypatch.setattr(supply.queue, 'notify', lambda m: sent.append(m) or True)
    env.home.mkdir(parents=True)
    (env.home / '2026-12-26.json').write_text('{broken')
    assert supply.main([]) == 1 and supply.main([]) == 1
    assert sum('研究供應失敗' in m for m in sent) == 1                  # 同日同一個錯只出聲一次
    assert sum('讀壞咗' in m for m in sent) == 1                        # 之後死機，壞日誌照樣出聲
    assert len(list(env.home.glob('2026-12-26.json.corrupt-*'))) == 1
    assert len(list(env.home.glob('crash-2026-12-26-*.json'))) == 1


def test_time_gate_first(env, monkeypatch):
    broken = env.tmp / 'broken.json'
    broken.write_text('{not json')
    status, _ = supply.run(env.ctx([broken], datetime(2026, 12, 26, 7, 0, tzinfo=SYD)))
    assert status == 'before_time' and env.sent == [] and not env.batches.exists()
    assert json.loads((env.home / 'last_run.json').read_text())['status'] == 'before_time'
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(env.control))
    monkeypatch.setattr(supply, 'datetime', SimpleNamespace(now=lambda tz: datetime(2026, 12, 26, 9, 59, tzinfo=SYD)))
    monkeypatch.setattr(supply.queue, 'Queue', lambda root: pytest.fail('未夠鐘唔准開隊列'))
    monkeypatch.setattr(supply.queue, 'notify', lambda m: pytest.fail('未夠鐘唔准通知'))
    assert supply.main([]) == 0


def test_dry_run_never_writes(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    before = sorted(p for p in env.tmp.rglob('*'))
    text = supply.preview(env.ctx([path], send=lambda m: pytest.fail('sent')))
    assert '3 條未開' in text and '未做正式隊列預驗' in text and '乾跑' not in text
    assert sorted(p for p in env.tmp.rglob('*')) == before and env.q.added == []


def test_dry_run_failure_does_not_notify_or_write(env, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(env.control))
    monkeypatch.setattr(supply.queue, 'notify', lambda _: pytest.fail('notified'))
    monkeypatch.setattr(supply, 'preview', lambda _: (_ for _ in ()).throw(ValueError('broken')))
    assert supply.main(['--dry-run']) == 1
    assert not env.control.exists()


def test_preview_design_only_does_not_require_inputs(env):
    path, _ = make_round(env, good=frozenset({('rate', 'venue')}))
    result = supply.preview(env.ctx([path]))
    assert 'rate venue' in result and '要總指揮設計' in result
    assert '現行底輸入表 OK' not in result


def test_resume_deleted_scoring_file_is_needs_input(env, monkeypatch):
    path, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    spec['scoring'] = {'paths': ['engine/score.py'],
                       'sha256': supply.scoring_sha(['engine/score.py'], env.repo)}
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    monkeypatch.setattr(supply, 'checkpoint', lambda step: (_ for _ in ()).throw(Crash()) if step == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    monkeypatch.setattr(supply, 'checkpoint', lambda step: None)
    (env.repo / 'engine/score.py').unlink()
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    assert not env.q.added


def test_unsupported_questions_are_recorded_and_supported_dispatched(env):
    path, cfg = make_round(env, good=frozenset({('rate', 'venue'), ('rate', 'interaction'), ('pace', 'weight')}))
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'opened'
    pre = prereg(env)
    assert [x[:2] for x in pre['clue_ids']] == [['pace', 'weight']]
    assert len(pre['method']['family']) == 15
    assert '--missing=nba:rate:venue' in pre['judge']['args']
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    assert any('要總指揮設計' in x['note'] for x in items)


def test_alt_cannot_be_outcome(env):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg, alt='y')
    with pytest.raises(supply.NeedsInput, match='第二個底'):
        supply.load_inputs(env.ctx([]), 'nba', cfg)


def test_alt_column_must_exist_in_each_input(env):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    spec['alt'] = 'z_rate_alt'
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='欠第二個底欄位'):
        supply.load_inputs(env.ctx([]), 'nba', cfg)
    path = Path(next(iter(spec['files'])))
    lines = path.read_text().splitlines()
    path.write_text(lines[0] + ',z_rate_alt\n' + ''.join(line + ',0.2\n' for line in lines[1:]))
    spec['columns'].append('z_rate_alt')
    spec['files'][str(path)] = sha(path.read_bytes())
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    assert supply.load_inputs(env.ctx([]), 'nba', cfg)['alt'] == 'z_rate_alt'


def test_resume_rechecks_scoring_and_registers_before_last_job(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    pre = prereg(env)
    assert (env.q.root / 'judges' / pre['judge']['id'] / 'state.json').exists()
    assert not env.q.added
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    assert not env.q.added


def test_structurally_bad_log_and_round_are_isolated(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    broken = env.tmp / 'invalid-round.json'
    broken.write_text(json.dumps({'platform': []}))
    env.home.mkdir(parents=True)
    (env.home / '2026-12-26.json').write_text('{"domains":null}')
    assert supply.run(env.ctx([broken, path]))[0] == 'failed'
    assert len(env.q.added) == 1
    assert list(env.home.glob('2026-12-26.json.corrupt-*'))


def test_resume_supersedes_despite_other_bad_round(env, monkeypatch):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'prereg' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    make_inputs(env, cfg)
    broken = env.tmp / 'bad.json'
    broken.write_text('{')
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    supply.run(env.ctx([broken, path], DAY2))
    assert len(env.q.added) == 1


def test_dry_run_corrupt_state_read_only(env):
    env.batches.mkdir(parents=True)
    pre = {'batch': 'nba-abc', 'domain': 'nba', 'clue_ids': []}
    (env.batches / 'nba-abc.prereg.json').write_text(json.dumps(pre))
    bad = env.batches / 'nba-abc.state.json'
    bad.write_text('{')
    supply.preview(env.ctx([]))
    assert bad.read_text() == '{'
    assert not list(env.batches.glob('*.corrupt-*'))


def test_tampered_judge_args_rejected(env, monkeypatch):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'prereg' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    file = next(env.batches.glob('*.prereg.json'))
    doc = json.loads(file.read_text())
    doc['judge']['args'][0] = '--clues=[]'
    file.write_text(json.dumps(doc))
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    assert supply.run(env.ctx([path], DAY2))[0] == 'failed'
    assert not env.q.added


def test_failed_partial_batch_is_not_further_dispatched(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda name: (_ for _ in ()).throw(Crash()) if name == 'job_added' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    pre = prereg(env)
    env.q.move(pre['jobs'][0]['id'], 'failed')
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    supply.run(env.ctx([path], DAY2))
    assert len(env.q.added) == 1
    assert not count(env, '開咗確認')


def test_completed_dispatch_resumes_after_scoring_changes(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    finish(env, pre)
    def crash_after_last(name):                                        # 第二張（最後一張）入咗隊、未標 opened 就死
        if name == 'job_added' and len(env.q.added) == 2:
            raise Crash()
    monkeypatch.setattr(supply, 'checkpoint', crash_after_last)
    with pytest.raises(Crash):
        supply.run(env.ctx([path], DAY1_LATER))
    for job in pre['jobs'][1:]:
        env.q.move(job['id'], 'done')
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    monkeypatch.setattr(supply, 'checkpoint', lambda name: None)
    assert supply.run(env.ctx([path], DAY2))[0] == 'opened'
    assert json.loads((env.batches / f"{pre['batch']}.state.json").read_text())['opened']
    assert len(env.q.added) == 2


def test_input_table_hash_uses_parsed_bytes(env, monkeypatch):
    _, cfg = make_round(env)
    make_inputs(env, cfg)
    path = env.control / 'learning/confirm_inputs/nba.json'
    original = path.read_bytes()
    sha_file = supply.sha_file
    def change_table(p):
        path.write_text('{"different": true}')
        return sha_file(p)
    monkeypatch.setattr(supply, 'sha_file', change_table)
    spec = supply.load_inputs(env.ctx([]), 'nba', cfg)
    assert spec['table_sha256'] == sha(original)

@pytest.mark.parametrize('damage', ['missing', 'changed'])
def test_resume_rechecks_input_registration(env, monkeypatch, damage):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda step: (_ for _ in ()).throw(Crash()) if step == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    table = env.control / 'learning/confirm_inputs/nba.json'
    if damage == 'missing':
        table.unlink()
    else:
        doc = json.loads(table.read_text())
        doc['cutoff'] = '2020-12-31'
        table.write_text(json.dumps(doc))
    monkeypatch.setattr(supply, 'checkpoint', lambda step: None)
    status, message = supply.run(env.ctx([path], DAY1_LATER))
    assert status == 'needs_input'
    if damage == 'changed':                                            # 新表截止日早過資料：正式預驗攔，唔寫新登記、唔登記新判官
        assert '正式隊列預驗失敗' in message
    assert not env.q.added
    assert len(list(env.batches.glob('*.prereg.json'))) == 1
    assert len(list((env.q.root / 'judges').iterdir())) == 1


def test_missing_nba_columns_are_rejected(env):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    f = Path(next(iter(spec['files'])))
    f.write_text('date,game_id,y\n2021-01-01,123,1\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='欄位白名單'):
        supply.load_inputs(env.ctx([]), 'nba', cfg)


def test_tampered_prereg_cannot_be_superseded(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    target = env.batches / f"{pre['batch']}.prereg.json"
    pre['jobs'][0]['id'] = 'fake'
    target.write_text(json.dumps(pre))
    make_inputs(env, cfg)
    with pytest.raises(ValueError):
        supply.supersede_unqueued(env.ctx([path]), target, 'nba')


def test_corrupt_followup_state_is_reported(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    (env.q.root / 'judges' / pre['judge']['id'] / 'state.json').write_text('{')
    ctx = env.ctx([path], DAY2)
    supply.reconcile(ctx)
    assert any('對帳' in note for note in ctx.notes)


def test_queued_program_keeps_remote_input_guards(env):
    # 取代舊「本機拒缺值／行數唔夠／單日」測試：新設計唔喺本機重複守，改由入隊程式本身（同遠端計法同一份）守。
    # 風險 = 入隊嗰份程式冇咗呢啲守門 → 壞表都計出結果。
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'opened'
    [job] = prereg(env)['jobs']
    item = json.loads((env.q.root / 'pending' / f"{job['id']}.json").read_text())
    program = Path(item['args']['script']).read_text()
    assert 'if len(table) < MIN_ROWS' in program                       # 行數唔夠（dimension_deep_remote.run）
    assert "raise ValueError('輸入表有缺值')" in program                 # NBA 缺值（dimension_deep_nba.prepare）
    assert 'def folds_of(day)' in program and "main_confirm(JOB_CONFIRM, '/content'" in program


@pytest.mark.parametrize('error', ['ValueError: 表太細或者主要欄有缺值', 'ValueError: 輸入表有缺值',
                                   'ValueError: zero-size array to reduction operation minimum which has no identity'])
def test_remote_input_guard_failure_stops_batch_and_keeps_error(env, error):
    # 遠端守門（行數唔夠／缺值／單日冇時間分段）令單失敗：要出聲一次、保留錯誤、唔再派餘下嗰張。
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    ident = pre['jobs'][0]['id']
    record = env.q.root / 'pending' / f'{ident}.json'
    record.write_text(json.dumps({**json.loads(record.read_text()), 'error': error}))
    env.q.move(ident, 'failed')
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    assert len(env.q.added) == 1
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    assert any(pre['batch'] in x.get('note', '') and error in x['note'] for x in items)
    supply.run(env.ctx([path], DAY1_T3))
    assert count(env, '未能判') == 1 and len(env.q.added) == 1


@pytest.mark.parametrize('contents', [None, '{}', '{'])
def test_bad_followup_state_is_reported_once_per_run(env, contents):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    state = env.q.root / 'judges' / pre['judge']['id'] / 'state.json'
    if contents is None:
        state.unlink()
    else:
        state.write_text(contents)
    ctx = env.ctx([path], DAY2)
    supply.reconcile(ctx)
    supply.reconcile(ctx)
    assert len([note for note in ctx.notes if '對帳' in note]) == 1


def test_seed_keeps_historical_seventeen_clues():
    seed = json.loads(supply.SEED.read_text())
    assert {b['domain']: len(b['clues']) for b in seed['batches']} == {'hkjc': 2, 'au': 4, 'nba': 4, 'tennis': 7}
    assert all(b['experiment'] == 'EXP-20261226-10' and all(supply.HEX64.fullmatch(h) for h in b['input_sha256']) for b in seed['batches'])


@pytest.mark.parametrize('change', ['table', 'scoring', 'judge'])
def test_revalidate_before_each_job(env, monkeypatch, change):
    # 第一張派咗之後，輸入表／評分版本／判官登記變咗：第一張 done 都唔准派第二張。
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    if change == 'table':
        (env.control / 'learning/confirm_inputs/nba.json').unlink()
    elif change == 'scoring':
        (env.repo / 'engine/score.py').write_text('W = 2\n')
    else:
        (env.q.root / 'judges' / pre['judge']['id'] / 'state.json').unlink()
    finish(env, pre)
    status, _ = supply.run(env.ctx([path], DAY2))
    assert status == ('failed' if change == 'judge' else 'needs_input')
    assert env.q.added == [pre['jobs'][0]['id']]
    state_path = env.batches / f"{pre['batch']}.state.json"
    assert not state_path.exists() or not json.loads(state_path.read_text()).get('opened')


def test_unsupported_only_has_design_message(env):
    path, _ = make_round(env, good={('rate', 'venue')})
    status, message = supply.run(env.ctx([path]))
    assert status == 'no_clue' and '要總指揮設計' in message
    items = json.loads((env.control / 'learning/colab_backlog.json').read_text())['items']
    assert len(items) == 1 and '要總指揮設計' in items[0]['title']
    assert not env.q.added


def test_twenty_input_files_are_accepted(env):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    original = Path(next(iter(spec['files'])))
    for i in range(1, 20):
        target = original.with_name(f'nba.{i:02}.csv')
        target.write_bytes(original.read_bytes())
        spec['files'][str(target)] = sha(target.read_bytes())
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    assert len(supply.load_inputs(env.ctx([]), 'nba', cfg)['files']) == 20


def test_missing_input_directory_is_not_recreated(env, monkeypatch):
    import shutil
    path, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    monkeypatch.setattr(supply, 'checkpoint', lambda step: (_ for _ in ()).throw(Crash()) if step == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    folder = Path(next(iter(spec['files']))).parent
    shutil.rmtree(folder)
    monkeypatch.setattr(supply, 'checkpoint', lambda step: None)
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    assert not folder.exists()


def test_nba_mismatched_optional_columns_rejected(env):
    _, cfg = make_round(env)
    spec = make_inputs(env, cfg)
    first = Path(next(iter(spec['files'])))
    second = first.with_name('nba.01.csv')
    lines = first.read_text().splitlines()
    second.write_text(lines[0] + ',team_id\n' + '\n'.join(row + ',123' for row in lines[1:]) + '\n')
    spec['files'][str(second)] = sha(second.read_bytes())
    (env.control / 'learning/confirm_inputs/nba.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput):
        supply.load_inputs(env.ctx([]), 'nba', cfg)


@pytest.mark.parametrize('field', ['tries', 'sent', 'title'])
def test_missing_followup_fields_rejected(env, field):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    supply.run(env.ctx([path]))
    pre = prereg(env)
    state = env.q.root / 'judges' / pre['judge']['id'] / 'state.json'
    doc = json.loads(state.read_text())
    del doc[field]
    state.write_text(json.dumps(doc))
    ctx = env.ctx([path], DAY2)
    supply.reconcile(ctx)
    assert any('對帳' in note for note in ctx.notes)


# 舊 ('b1', '') 刪走：本機唔再守缺值，改由遠端守（test_queued_program_keeps_remote_input_guards）。
# 舊 ('date', '2026-12-01') 刪走：實際係被「同場跨日」攔（已有 test_hkjc_cross_day_unit_is_rejected），
# 唔係截止日閘；截止日閘改由 test_formal_preflight_blocks_forbidden_dates 用正式預驗驗。
@pytest.mark.parametrize('column,value', [('date', '01/03/2021')])
def test_hkjc_invalid_cells_rejected(env, column, value):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    columns = lines[0].split(',')
    row = lines[1].split(',')
    row[columns.index(column)] = value
    f.write_text(lines[0] + '\n' + ','.join(row) + '\n' + '\n'.join(lines[2:]) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput):
        supply.load_inputs(env.ctx([]), 'hkjc', cfg)


def test_hkjc_cross_day_unit_is_rejected(env):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    index = lines[0].split(',').index('unit')
    rows = [line.split(',') for line in lines[1:]]
    rows[-1][index] = rows[0][index]
    f.write_text(lines[0] + '\n' + '\n'.join(','.join(row) for row in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='跨日'):
        supply.load_inputs(env.ctx([]), 'hkjc', cfg)


def test_hkjc_numeric_unit_alias_across_days_is_rejected(env):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    index = lines[0].split(',').index('unit')
    rows = [line.split(',') for line in lines[1:]]
    rows[0][index], rows[-1][index] = '001', '1'
    f.write_text(lines[0] + '\n' + '\n'.join(','.join(row) for row in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='跨日'):
        supply.load_inputs(env.ctx([]), 'hkjc', cfg)


@pytest.mark.parametrize(('domain', 'column', 'first', 'last'), [
    ('hkjc', 'unit', '0', '-0'),
    ('nba', 'game_id', '123', '123'),
    ('tennis', 'match_id', '123', '123'),
])
def test_identifier_reused_across_days_is_rejected(env, domain, column, first, last):
    cfg = {'round': 'r9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, domain)
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    index = lines[0].split(',').index(column)
    rows = [line.split(',') for line in lines[1:]]
    rows[0][index], rows[-1][index] = first, last
    f.write_text(lines[0] + '\n' + '\n'.join(','.join(row) for row in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs' / f'{domain}.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='跨日'):
        supply.load_inputs(env.ctx([]), domain, cfg)


def test_zero_unit_on_one_day_is_valid(env):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    index = lines[0].split(',').index('unit')
    rows = [line.split(',') for line in lines[1:]]
    rows[0][index] = '0'
    f.write_text(lines[0] + '\n' + '\n'.join(','.join(row) for row in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    assert supply.load_inputs(env.ctx([]), 'hkjc', cfg)['round'] == 'h9'


def test_hkjc_extra_column_is_rejected(env):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    lines = f.read_text().splitlines()
    f.write_text('\n'.join([lines[0] + ',betfair_odds', *(line + ',2' for line in lines[1:])]) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput, match='欄位白名單'):
        supply.load_inputs(env.ctx([]), 'hkjc', cfg)


def test_existing_queue_output_mismatch_rejected(env):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'opened'
    pre = prereg(env)
    job = pre['jobs'][0]
    record = env.q.root / 'pending' / (job['id'] + '.json')
    item = json.loads(record.read_text())
    item['args']['output'] = ['/content/different.json']
    record.write_text(json.dumps(item))
    with pytest.raises(ValueError, match='指紋唔符'):
        supply.add_job(env.ctx([path]), pre, job)


def test_staged_dispatch_waits_for_smallest_and_resumes(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    assert len(env.q.added) == 1
    assert len(pre['jobs'][0]['clues']) == 1
    assert (env.q.root / 'judges' / pre['judge']['id'] / 'state.json').exists()
    supply.run(env.ctx([path], DAY1_LATER))
    assert len(env.q.added) == 1
    env.q.move(pre['jobs'][0]['id'], 'done')
    assert supply.run(env.ctx([path], DAY2))[0] == 'opened'
    assert len(env.q.added) == 2


def test_existing_job_verification_does_not_read_input(env, monkeypatch):
    path, cfg = make_round(env)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'opened'
    pre = prereg(env)
    Path(next(iter(pre['inputs']['files']))).unlink()
    monkeypatch.setattr(supply.queue, 'apply_domain', lambda *_: (_ for _ in ()).throw(AssertionError('讀咗 CSV')))
    supply.add_job(env.ctx([]), pre, pre['jobs'][0])


def test_needs_input_notification_retries_same_day(env):
    path, _ = make_round(env)
    assert supply.run(env.ctx([path], send=lambda _: False))[0] == 'needs_input'
    supply.run(env.ctx([path], DAY1_LATER))
    assert any('現行底輸入表' in text for text in env.sent)


@pytest.mark.parametrize('damage', ['date', 'width', 'unit'])
def test_hkjc_input_rejects_ambiguous_dates_rows_and_pandas_units(env, damage):
    cfg = {'round': 'h9', 'last_day': '2026-11-30'}
    spec = make_inputs(env, cfg, 'hkjc')
    f = Path(next(iter(spec['files'])))
    supply.load_inputs(env.ctx([]), 'hkjc', cfg)
    lines = f.read_text().splitlines()
    cols = lines[0].split(',')
    rows = [line.split(',') for line in lines[1:]]
    if damage == 'date':
        rows[0][cols.index('date')] = '01/02/2021'
    elif damage == 'width':
        rows[0].append('extra')
    else:
        for row in rows:
            row[cols.index('unit')] = str(100 + int(row[cols.index('date')][-2:]))
        rows[0][cols.index('unit')] = '91'
        rows[1][cols.index('unit')] = '91.00000000000001'
    f.write_text(lines[0] + '\n' + '\n'.join(','.join(r) for r in rows) + '\n')
    spec['files'][str(f)] = sha(f.read_bytes())
    (env.control / 'learning/confirm_inputs/hkjc.json').write_text(json.dumps(spec))
    with pytest.raises(supply.NeedsInput):
        supply.load_inputs(env.ctx([]), 'hkjc', cfg)


def test_failed_staged_batch_stays_needs_input(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    env.q.move(pre['jobs'][0]['id'], 'failed')
    assert supply.run(env.ctx([path], DAY1_LATER))[0] == 'needs_input'
    assert len(env.q.added) == 1
    assert supply.run(env.ctx([path], DAY2))[0] == 'no_clue'


def test_staged_scoring_expiry_blocks_remaining_job(env):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    assert supply.run(env.ctx([path]))[0] == 'waiting'
    pre = prereg(env)
    env.q.move(pre['jobs'][0]['id'], 'done')
    (env.repo / 'engine/score.py').write_text('W = 2\n')
    assert supply.run(env.ctx([path], DAY2))[0] == 'needs_input'
    assert len(env.q.added) == 1


def test_restore_superseded_registration_reuses_immutable_prereg(env, monkeypatch):
    path, cfg = make_round(env, good=THREE)
    make_inputs(env, cfg)
    table = env.control / 'learning/confirm_inputs/nba.json'
    original = table.read_bytes()
    monkeypatch.setattr(supply, 'checkpoint', lambda step: (_ for _ in ()).throw(Crash()) if step == 'registered' else None)
    with pytest.raises(Crash):
        supply.run(env.ctx([path]))
    old = prereg(env)
    changed = json.loads(original)
    changed['cutoff'] = '2020-01-01'
    table.write_text(json.dumps(changed))
    monkeypatch.setattr(supply, 'checkpoint', lambda step: None)
    monkeypatch.setattr(supply, 'preflight', lambda domain, clues, spec: (_ for _ in ()).throw(supply.NeedsInput('截止日無效')) if spec['cutoff'] == '2020-01-01' else None)
    assert supply.run(env.ctx([path], DAY2))[0] == 'needs_input'
    table.write_bytes(original)
    assert supply.run(env.ctx([path], DAY3))[0] == 'waiting'
    assert prereg(env) == old
    assert len(env.q.added) == 1
