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
    cfg = D.read(D.ROUND)
    assert set(cfg['order']) == set(R.DIMS) and cfg['last_day'] <= '2024-07-31' and cfg['files']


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
