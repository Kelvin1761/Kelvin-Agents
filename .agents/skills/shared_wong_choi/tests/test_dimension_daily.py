import fcntl
import hashlib
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parents[1]
# 隊列用 .agents/scripts/colab_job.py，同呢個資料夾嘅 colab_job.py 撞名：載入時暫時讓路，完咗還原畀其他測試。
_path, _clash = list(sys.path), sys.modules.pop('colab_job', None)
sys.path.insert(0, str(HERE))
import dimension_daily as D  # noqa: E402
import dimension_deep_remote as R  # noqa: E402
sys.path[:] = _path
sys.modules.pop('colab_job', None)
if _clash is not None:
    sys.modules['colab_job'] = _clash

SYD = ZoneInfo('Australia/Sydney')
NOW = datetime(2026, 12, 24, 7, 0, tzinfo=SYD)
NEXT = datetime(2026, 12, 25, 7, 0, tzinfo=SYD)


@pytest.fixture
def env(tmp_path):
    base = tmp_path / 'table'
    base.mkdir()
    f = base / 'hkjc.0.csv'
    f.write_text('date,y\n2021-01-01,1\n')
    cfg = dict(round='r1', engine='e', alpha=.05, last_day='2024-07-31', table=str(base),
               files={f.name: hashlib.sha256(f.read_bytes()).hexdigest()}, order=dict(race_shape='檔位', stability='狀態'))
    sent = []
    return D.colab_queue.Queue(tmp_path / 'q'), tmp_path / 'control', cfg, sent, lambda t: sent.append(t) or True


def stats(delta=-.0001, se=.001, **over):
    p = math.erfc(-delta / se / math.sqrt(2)) / 2
    return {**dict(delta=delta, se=se, lo=delta - 1.96 * se, hi=delta + 1.96 * se, p=p, fake_better=.01), **over}


def finish(q, ident, state='done', dim='race_shape', check=None, **extra):
    src = q.root / 'pending' / f'{ident}.json'
    item = json.loads(src.read_text())
    if state == 'done':
        out = q.root / 'results' / ident / 'attempt-1' / 'dimension.json'
        out.parent.mkdir(parents=True)
        checks = {k: check or stats() for k in D.LABELS}
        out.write_text(json.dumps({**dict(dimension=dim, rows=D.MIN_ROWS, nulls=D.NULLS, checks=checks), **extra}))
        item['outputs'] = [D.colab_queue.colab_job.inspect_result(out, out.parent)]
    else:
        item['error'] = '開唔到機'
    src.unlink()
    (q.root / state / f'{ident}.json').write_text(json.dumps(item))


def test_one_per_day_then_reports_and_stops_after_the_round(env):
    q, control, cfg, sent, send = env
    assert '已入隊 race_shape' in D.step(q, control, cfg, send, NOW)
    assert 'pending' in D.step(q, control, cfg, send, NOW)              # 未跑完唔會重複入隊
    item = json.loads((q.root / 'pending/dim-r1-race_shape.json').read_text())
    assert item['args']['holdout_after'] == '2024-07-31' and item['args']['output'] == [D.OUTPUT]
    assert Path(item['args']['script']).read_text().startswith("JOB_DIMENSION = 'race_shape'\n")
    finish(q, 'dim-r1-race_shape', check=stats(-.005))
    assert '今日已派' in D.step(q, control, cfg, send, NOW)
    assert len(sent) == 1 and '有線索' in sent[0] and '進度 1/2' in sent[0] and '唔會改分' in sent[0]
    D.step(q, control, cfg, send, NOW)
    assert len(sent) == 1                                               # 唔會重複通知
    assert '已入隊 stability' in D.step(q, control, cfg, send, NEXT)
    finish(q, 'dim-r1-stability', dim='stability')
    assert D.step(q, control, cfg, send, NEXT) == '行完一轉'
    assert D.step(q, control, {**cfg, 'files': {}}, send, NEXT) == '行完一轉'     # 做完兼報完：之後改程式唔再日日報錯
    rows = [D.read(D.folder(control, cfg) / f'{d}.json') for d in cfg['order']]
    assert '有線索' in rows[0]['conclusion'] and '未證實' in rows[1]['conclusion'] and rows[0]['total'] == 2
    assert '自動停低' in sent[1] and '未證實有得改善' in sent[1]
    assert not list((q.root / 'pending').glob('*.json'))


def test_failed_or_wrong_result_is_reported_not_called_clean(env):
    q, control, cfg, sent, send = env
    D.step(q, control, cfg, send, NOW)
    finish(q, 'dim-r1-race_shape', state='failed')
    D.step(q, control, cfg, send, NEXT)
    assert '跑唔到：開唔到機' in sent[0]
    finish(q, 'dim-r1-stability', dim='race_shape')                    # 結果係另一個維度
    D.step(q, control, cfg, send, NEXT)
    assert '結果唔係呢個維度' in sent[1]


@pytest.mark.parametrize('bad', [dict(check=stats(-.005, p=-1)), dict(check=stats(-.0001, p=.0001)), dict(check=stats(-.005, hi=1.)),
                                 dict(check=stats(-.005, se=float('nan'))), dict(rows=5), dict(nulls=3), dict(rows=None)])
def test_impossible_numbers_are_never_a_clue(env, bad):
    q, control, cfg, sent, send = env
    D.step(q, control, cfg, send, NOW)
    finish(q, 'dim-r1-race_shape', **{'check': stats(-.005), **bad})
    D.step(q, control, cfg, send, NOW)
    assert '跑唔到' in sent[0] and '有線索' not in sent[0]


def test_never_two_jobs_in_one_day_and_failed_enqueue_can_retry(env, monkeypatch):
    q, control, cfg, sent, send = env
    real = D.enqueue
    monkeypatch.setattr(D, 'enqueue', lambda *a: (_ for _ in ()).throw(OSError('x')))
    with pytest.raises(OSError):
        D.step(q, control, cfg, send, NOW)
    def lost_power(*a):
        real(*a)
        raise SystemExit
    monkeypatch.setattr(D, 'enqueue', lost_power)
    with pytest.raises(SystemExit):
        D.step(q, control, cfg, send, NOW)                              # 入咗隊即刻斷電
    monkeypatch.setattr(D, 'enqueue', real)
    finish(q, 'dim-r1-race_shape')
    assert '今日已派' in D.step(q, control, cfg, send, NOW)


def test_rules_are_frozen_within_a_round_and_only_one_dispatcher_runs(env):
    q, control, cfg, sent, send = env
    D.step(q, control, cfg, send, NOW)
    with pytest.raises(ValueError, match='新一轉'):
        D.step(q, control, {**cfg, 'alpha': .2}, send, NOW)
    with pytest.raises(ValueError, match='新一轉'):
        D.step(q, control, {**cfg, 'order': dict(reversed(list(cfg['order'].items())))}, send, NOW)
    with (D.folder(control, cfg) / '.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert '另一個' in D.step(q, control, cfg, send, NOW)


def test_unsent_message_is_retried(env):
    q, control, cfg, sent, send = env
    D.step(q, control, cfg, send, NOW)
    finish(q, 'dim-r1-race_shape')
    D.step(q, control, cfg, lambda t: False, NOW)
    D.step(q, control, cfg, send, NOW)
    assert len(sent) == 1


def test_waits_for_morning_and_refuses_changed_table(env):
    q, control, cfg, sent, send = env
    assert '未到時間' in D.step(q, control, cfg, send, NOW.replace(hour=5))
    (Path(cfg['table']) / 'hkjc.0.csv').write_text('date,y\n2021-01-01,0\n')
    with pytest.raises(ValueError, match='指紋唔符'):
        D.step(q, control, cfg, send, NOW)
    with pytest.raises(D.Offline):
        D.step(q, control, {**cfg, 'round': 'r2', 'table': '/nope'}, send, NOW)
    assert not list((q.root / 'pending').glob('*.json'))


def test_holm_needs_significance_improvement_and_beating_fakes():
    row = lambda p, d=-1, f=.01: dict(p=p, delta=d, fake_better=f)  # noqa: E731
    names = list(D.LABELS)
    checks = dict(zip(names, [row(.009), row(.02), row(.012), row(.5), row(.6)]))
    assert D.judge(checks, .05) == [names[0], names[2]]                 # .02 > .05/3
    assert D.judge(dict(zip(names, [row(.001, f=.2), *[row(.5)] * 4])), .05) == []


def test_round_config_matches_remote_dimensions():
    cfg = D.read(D.ROUNDS[0])
    assert D.program(cfg) == D.REMOTE.read_text(encoding='utf-8')          # 香港第一轉已封存，程式一個字都唔可以變
    assert set(cfg['order']) == set(R.DIMS) and cfg['last_day'] <= '2024-07-31' and cfg['files']


def au_program():
    cfg = D.read(D.ROUNDS[1])
    space = {'__name__': 'au'}
    exec(compile(D.program(cfg), 'au_dimension.py', 'exec'), space)
    return cfg, space


def au_rows(space, races=300):
    rng, rows = np.random.default_rng(3), []
    names = {c for own, raw in space['DIMS'].values() for c in own + raw} | {f'm_{k}' for k in space['DIMS'] if k != 'distance'}
    for r in range(races):
        day, n = str(np.datetime64('2026-08-05') + r // 4), 9
        place = [*rng.permutation(n - 1) + 1, np.nan]                    # 最後一匹退出
        rows += [dict(date=day, race_id=f'{day}|randwick|{r % 4 + 1}', horse_no=i + 1, finish_pos=place[i], ability=rng.normal(70, 5),
                      **{c: rng.normal(60, 8) for c in names}) for i in range(n)]
    return pd.DataFrame(rows).assign(z_wet_going_no=lambda t: 3. + 4 * (t.index // 9 % 2), z_synth_today=0., distance_m=1200. + 200 * (np.arange(len(rows)) // 9 % 3))


def test_au_round_matches_its_program_and_upload_rules(tmp_path):
    cfg, space = au_program()
    assert set(cfg['order']) == set(space['DIMS']) and cfg['last_day'] == '2026-11-23' and cfg['platform'] == 'au' and cfg['files']
    path = tmp_path / 'au.0.csv'
    au_rows(space, 8).to_csv(path, index=False)
    from datetime import date
    D.colab_queue.validate_domain_csv(path, 'au', date(2026, 11, 23), set())      # 欄名全部喺准上載名單


def test_au_features_ignore_results_and_every_dimension_runs():
    cfg, space = au_program()
    rows = au_rows(space)
    rows.loc[rows.index % 45 == 0, 'z_wet_going_no'] = np.nan
    t = space['prepare'](rows)
    before = space['prepare'](rows.assign(finish_pos=np.nan))         # 賽後名次唔可以影響任何賽前欄
    pd.testing.assert_frame_equal(t.drop(columns=['y', 'finish_pos']), before.drop(columns=['y', 'finish_pos']))
    assert (t.y.isna() == t.finish_pos.isna()).all() and (t.groupby('unit').y.sum() == 3).all() and np.allclose(t.b2, np.log(3 / 6))
    assert set(t.x_hv) == {0., .5, 1.}
    space['QUESTIONS'], space['MIN_ROWS'] = ('weight', 'shape', 'venue', 'interaction'), 100
    t['m_distance'] = t.f_distance_score
    for dim in cfg['order']:
        assert set(space['run'](dim, t.copy(), 1)['checks']) == set(space['QUESTIONS'])


def nba_program():
    space = {'__name__': 'nba'}
    exec(compile(D.program(D.read(D.ROUNDS[2])), 'nba_dimension.py', 'exec'), space)
    return space


def nba_rows(n=6000):
    rng, space = np.random.default_rng(5), nba_program()
    names = {'z_rate_model'} | {c for a, b in space['DIMS'].values() for c in a + b}
    t = pd.DataFrame({c: rng.normal(0, .3, n) for c in sorted(names)})
    day = np.arange(n) * 60 // n
    return space, t.assign(game_id=day * 10 + np.arange(n) % 8, player_id=np.arange(n) % 97, stat=np.array(['PTS', 'REB', 'AST', 'FG3M'])[np.arange(n) % 4],
                           z_rest_home=1. - 2 * (rng.random(n) < .5), z_minutes_level=3.4 + rng.normal(0, .2, n),
                           z_opp_factor=rng.exponential(.3, n) + .2, z_minutes_trend=rng.exponential(.3, n) + .2,
                           date=[str(np.datetime64('2026-01-01') + d) for d in day])


def nba_checks(z, questions):
    space, t = nba_rows()
    t['y'] = (np.random.default_rng(2).random(len(t)) < 1 / (1 + np.exp(-(t.z_rate_model + z(t))))).astype(int)
    space['QUESTIONS'] = questions
    checks = space['run']('minutes', space['prepare'](t), 20)['checks']
    return {k: c['p'] < .01 and c['delta'] < 0 and c['fake_better'] < .05 for k, c in checks.items()}


def test_nba_round_matches_program_and_upload_rules(tmp_path):
    space, t = nba_rows(400)
    cfg = D.read(D.ROUNDS[2])
    assert cfg['platform'] == 'nba' and set(cfg['order']) == set(space['DIMS']) and set(cfg['labels']) <= set(D.LABELS)
    path = tmp_path / 'nba.0.csv'
    t.assign(y=0).to_csv(path, index=False)
    from datetime import date
    D.colab_queue.validate_domain_csv(path, 'nba', date(2026, 11, 30), {date(2026, 11, 1)})


def test_nba_features_do_not_depend_on_who_else_played():
    space, t = nba_rows(2000)
    t['y'] = 0
    space['prepare'](t)
    whole = space['inside'](t.z_opp_factor.to_numpy(), None)
    keep = np.arange(2000) != 1998                                     # 尾日少咗一個人上陣，其他人嘅數字唔可以變
    fewer = t[keep].reset_index(drop=True)
    space['prepare'](fewer)
    assert np.allclose(whole[keep], space['inside'](fewer.z_opp_factor.to_numpy(), None))


def test_nba_checks_only_flag_what_was_planted():
    ask = ('weight', 'shape', 'venue', 'interaction')
    assert not any(nba_checks(lambda t: 1.7 * t.z_opp_factor, ask).values())                      # 只係對手本身有作用
    assert not any(nba_checks(lambda t: -3 * (t.z_opp_factor - .5) ** 2, ask).values())            # 對手太高太低都差，都唔係互相影響
    assert not any(nba_checks(lambda t: .8 * (t.stat == 'PTS'), ask).values())                     # 只係得分項整體偏差
    assert nba_checks(lambda t: 1.5 * t.z_minutes_trend, ask)['weight']
    assert nba_checks(lambda t: 6 * (t.z_opp_factor - .5) * (t.z_minutes_trend - .5), ask)['interaction']
    assert nba_checks(lambda t: 3 * (t.z_minutes_trend - .5) * (t.stat == 'PTS'), ask)['venue']
    assert nba_checks(lambda t: -4 * (t.z_minutes_trend - .5).abs(), ask)['shape']                  # 太高太低都差都要睇到


@pytest.mark.parametrize('main,both,found', [(.9, 0., False), (0., .6, True)])
def test_au_interaction_is_not_fooled_by_the_other_dimension_alone(main, both, found):
    _, space = au_program()
    rows, rng = au_rows(space, 1200), np.random.default_rng(8)
    skew = rng.exponential(8, len(rows)) + 45                              # 偏斜分佈先會令乘積帶住本身作用
    rows['f_distance_score'], rows['m_stability'] = skew, rng.exponential(8, len(rows)) + 45
    z = lambda c: (rows[c] - rows.groupby('race_id')[c].transform('mean')) / 8  # noqa: E731
    pull = main * z('f_distance_score') + both * z('f_distance_score') * z('m_stability') + rng.gumbel(size=len(rows))
    rows['finish_pos'] = pull.groupby(rows.race_id).rank(ascending=False)
    space['QUESTIONS'] = ('weight', 'interaction')
    c = space['run']('stability', space['prepare'](rows), 20)['checks']['interaction']
    assert (c['p'] < .01 and c['delta'] < 0 and c['fake_better'] < .05) == found, c


def test_au_job_carries_its_domain_and_one_platform_failing_does_not_stop_the_other(env, monkeypatch, tmp_path):
    q, control, cfg, sent, send = env
    seen = []
    monkeypatch.setattr(q, 'add', lambda job, *a: seen.append(job))
    au = {**cfg, 'round': 'a1', 'platform': 'au', 'name': '澳洲馬', 'overlay': 'dimension_deep_au.py', 'last_day': '2026-11-23'}
    D.enqueue(q, au, 'race_shape', 'dim-a1-race_shape')
    assert seen[0]['domain'] == 'au' and seen[0]['holdout_after'] == '2026-11-23' and 'main_au' in Path(seen[0]['script']).read_text()
    assert D.folder(control, au).parent.name == 'au_daily' and D.folder(control, cfg).parent.name == 'hkjc_daily'
    bad, good, ran = tmp_path / 'bad.json', tmp_path / 'good.json', []
    bad.write_text('null')
    good.write_text(json.dumps(cfg))
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(control))
    monkeypatch.setattr(D, 'ROUNDS', (bad, good))
    monkeypatch.setattr(D, 'step', lambda q, c, cfg, send: ran.append(cfg['round']) or 'ok')
    monkeypatch.setattr(D.colab_queue, 'Queue', lambda: q)
    monkeypatch.setattr(D.colab_queue, 'notify', send)
    assert D.main() == 1 and ran == ['r1'] and len(sent) == 1
    assert D.main() == 1 and len(sent) == 1                                # 一日只嘈一次


def fake_table(effect=0., venue=0., seed=1, races=900):
    rng, rows = np.random.default_rng(seed), []
    for r in range(races):
        n, day = 10, str(np.datetime64('2021-09-01') + r // 9)
        s = rng.normal(0, 4, n)
        m = {f'm_{k}': rng.normal(60, 8, n) for k in R.DIMS}
        z = .14 * (s - s.mean()) + (effect + venue * (1 if r % 2 else -1)) * (m['m_race_shape'] - m['m_race_shape'].mean()) / 8 + rng.gumbel(size=n)
        y = (np.argsort(np.argsort(-z)) < 3).astype(float)
        if r % 50 == 0:
            y[-1] = np.nan                                              # 未完成
        for i in range(n):
            rows.append(dict(date=day, unit=r, y=y[i], b1=s[i] - s.mean(), b2=np.log(3 / 7), x_dist=1200., x_hv=r % 2, x_awt=0., **{k: v[i] for k, v in m.items()}))
    t = pd.DataFrame(rows)
    t['x_dist'] += 200 * (t.unit % 3)
    for c in {c for own, raw in R.DIMS.values() for c in own + raw} - set(t):
        t[c] = t.m_race_shape if c == 'f_draw_score' else rng.normal(60, 8, len(t))
    return t


@pytest.fixture
def linear_only(monkeypatch):
    monkeypatch.setattr(R, 'QUESTIONS', ('weight', 'shape', 'venue', 'interaction'))      # 樹模型要 lightgbm，只喺 Colab 裝


def test_weight_signal_does_not_make_the_other_questions_pass(linear_only):
    c = R.run('race_shape', fake_table(.5), nulls=20)['checks']
    assert c['weight']['p'] < 1e-4 and c['weight']['delta'] < 0 and c['weight']['fake_better'] < .05
    assert all(c[k]['p'] > .01 for k in ('shape', 'venue', 'interaction'))


def test_venue_signal_is_found_as_venue(linear_only):
    c = R.run('race_shape', fake_table(venue=.4), nulls=20)['checks']
    assert c['venue']['p'] < 1e-4 and c['venue']['fake_better'] < .05
    assert all(c[k]['p'] > .01 for k in ('weight', 'shape', 'interaction'))


def test_quiet_without_a_signal(linear_only):
    assert all(c['p'] > .01 for c in R.run('race_shape', fake_table(), nulls=20)['checks'].values())


def test_horses_that_did_not_finish_shape_the_field_but_are_not_scored(linear_only):
    t = fake_table()
    out = R.run('race_shape', t, nulls=1)
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    assert out['rows'] == int((R.folds_of(day)[0][1] | (day >= day[R.folds_of(day)[0][1]].min()))[t.y.notna()].sum())


def test_remote_only_trains_on_earlier_days():
    day = np.repeat(np.arange(100), 5)
    folds = R.folds_of(day)
    assert len(folds) == 6 and all(day[tr].max() < day[te].min() for tr, te in folds) and folds[-1][1][-1]


def test_raw_data_that_never_differs_inside_a_race_is_refused():
    t = fake_table()
    for c in R.DIMS['trainer_signal'][1]:
        t[c] = 1.
    with pytest.raises(ValueError, match='場內冇差異'):
        R.run('trainer_signal', t, nulls=1)


def tennis_program():
    space = {'__name__': 'tennis'}
    exec(compile(D.program(D.read(D.ROUNDS[3])), 'tennis_dimension.py', 'exec'), space)
    return space


def tennis_rows(n=6000):
    rng, space = np.random.default_rng(6), tennis_program()
    names = {'z_rating_model'} | {c for a, b in space['DIMS'].values() for c in a + b}
    t = pd.DataFrame({c: rng.normal(0, .4, n) for c in sorted(names)})
    day = np.arange(n) * 60 // n
    return space, t.assign(match_id=np.arange(n), tour=np.where(rng.random(n) < .3, 'WTA', 'ATP'), surface=np.where(rng.random(n) < .5, 'hard', 'clay'),
                           tier=np.where(rng.random(n) < .6, 'CHALLENGER', 'ATP_250'), date=[str(np.datetime64('2026-01-01') + d) for d in day])


def tennis_checks(z):
    space, t = tennis_rows()
    t['y'] = (np.random.default_rng(3).random(len(t)) < 1 / (1 + np.exp(-(t.z_rating_model + z(t))))).astype(int)
    space['QUESTIONS'] = ('weight', 'shape', 'venue', 'interaction')
    checks = space['run']('serve', space['prepare'](t), 20)['checks']
    return {k for k, c in checks.items() if c['p'] < .01 and c['delta'] < 0 and c['fake_better'] < .05}


def test_tennis_round_matches_program_and_upload_rules(tmp_path):
    from datetime import date
    space, t = tennis_rows(400)
    cfg = D.read(D.ROUNDS[3])
    assert cfg['platform'] == 'tennis' and set(cfg['order']) == set(space['DIMS']) and set(cfg['labels']) <= set(D.LABELS)
    path = tmp_path / 'tennis.0.csv'
    t.assign(y=0).to_csv(path, index=False)
    D.colab_queue.validate_domain_csv(path, 'tennis', date(2026, 11, 30), set())
    for bad in ('z_form_odds', 'z_level_bet365', 'z_pressure_back', 'z_level_lay', 'z_rest_x'):
        t.assign(y=0, **{bad: 1.91}).to_csv(path, index=False)
        with pytest.raises(ValueError, match='column not allowed'):
            D.colab_queue.validate_domain_csv(path, 'tennis', date(2026, 11, 30), set())


def test_tennis_result_does_not_depend_on_who_is_listed_first():
    space, t = tennis_rows(800)
    t['y'] = np.arange(800) % 2
    swap = t.assign(y=1 - t.y, **{c: -t[c] for c in t if c.startswith('z_') and c != 'z_h2h_n'})
    a, b = space['prepare'](t), space['prepare'](swap)
    pd.testing.assert_frame_equal(a, b)
    assert (a.b1 >= 0).all()
    side = np.where(t.z_rating_model < 0, -1, 1)
    assert np.allclose(a.m_rating, side * (t.z_rating_surface - t.z_rating_overall))                         # 場地對整體嘅份額
    assert np.allclose(a.m_pressure, side * (.6 * t.z_pressure_edge + .4 * t.z_pressure_big))


def test_tennis_training_stops_two_weeks_before_each_test_block():
    space, t = tennis_rows(6000)
    t['y'] = 0
    space['prepare'](t)
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    when = pd.to_datetime(t.date)
    folds = space['folds_of'](day)
    assert len(folds) == 6
    for tr, te in folds:
        assert tr.any() and (when[te].min() - when[tr].max()).days >= 14


def test_tennis_checks_only_flag_what_was_planted():
    assert tennis_checks(lambda t: 0 * t.z_serve_edge) == set()
    assert tennis_checks(lambda t: .6 * t.z_form_edge) == set()                                       # 其他維度嘅作用唔入發球數
    assert 'weight' in tennis_checks(lambda t: .8 * t.z_serve_edge)
    assert 'venue' in tennis_checks(lambda t: 1.5 * t.z_serve_edge * np.where(t.tour == 'WTA', 1, -.43))


def test_failed_error_alert_retries_when_dimension_recovers(tmp_path, monkeypatch):
    cfg = tmp_path / 'round.json'
    cfg.write_text('{}')
    control = tmp_path / 'control'
    monkeypatch.setattr(D, 'step', lambda *args: (_ for _ in ()).throw(RuntimeError('offline')))
    monkeypatch.setattr(D.colab_queue, 'notify', lambda _: False)
    assert D.one(cfg, control) == 1
    monkeypatch.setattr(D, 'step', lambda *args: 'recovered')
    sent = []
    monkeypatch.setattr(D.colab_queue, 'notify', lambda text: sent.append(text) or True)
    assert D.one(cfg, control) == 0
    assert len(sent) == 1 and 'offline' in sent[0]


def test_corrupt_warning_does_not_abort_other_domains(tmp_path, monkeypatch):
    a, b = tmp_path / 'a.json', tmp_path / 'b.json'
    a.write_text('{}'); b.write_text('{}')
    warned = tmp_path / 'learning/dimension_checks/_warned_a.json'
    warned.parent.mkdir(parents=True)
    warned.write_text('{broken')
    seen = []
    monkeypatch.setattr(D, 'ROUNDS', [a, b])
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(D, 'step', lambda q, c, cfg, n: seen.append(1) or 'ok')
    monkeypatch.setattr(D.colab_queue, 'notify', lambda text: True)
    assert D.main() == 1
    assert seen == [1]
def test_tennis_preprocessing_uses_first_training_fold_only():
    space, t = tennis_rows(6000)
    t['y'] = np.arange(len(t)) % 2
    t = space['prepare'](t)
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    expected = space['folds_of'](day)[0][0]
    class Captured(Exception):
        pass
    def capture(name, own, raw, d, unit):
        assert np.array_equal(d['early'], expected)
        raise Captured()
    space['columns'] = capture
    space['QUESTIONS'] = ('weight',)
    with pytest.raises(Captured):
        space['run']('serve', t, 0)
