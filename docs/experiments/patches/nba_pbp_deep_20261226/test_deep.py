"""合成逐球資料測試：python3 -m pytest docs/experiments/patches/nba_pbp_deep_20261226/test_deep.py"""
import re, sys
from pathlib import Path
import numpy as np, pandas as pd, pytest
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[3] / '.agents/skills/shared_wong_choi'), str(HERE.parents[3] / '.agents/scripts')]
import deep, deepfeat, judge5  # noqa: E402

H, A = 1, 2                                                  # 主隊球員 1–6、客隊 11–16；6 同 16 係後備
BASE = {c: 0 for c in deep.IDS} | {c: False for c in deep.FLAGS} | dict(game_id=1, game_date='2024-01-10', home_score=0, away_score=0, shot_distance=np.nan, coordinate_y=0.,
        shot_family=None, score_value=0, ft_number=np.nan, ft_trip_kind=None, foul_class=None, text='')


def ev(per, clock, **k):
    return {**BASE, 'period': per, 'start_quarter_seconds_remaining': float(clock), **k}


def sub(per, clock, out, into):
    return ev(per, clock, is_substitution=True, sub_out_player_id=out, sub_in_player_id=into, athlete_id_1=into)


def foul(per, clock, who, kind='personal', **k):
    return ev(per, clock, foul_class=kind, foul_player_id=who, athlete_id_1=who, **k)


def shot(per, clock, who, made=False, dist=1., family='layup', assist=0, **k):
    return ev(per, clock, is_field_goal=True, is_made_shot=made, shooter_player_id=who, athlete_id_1=who, assist_player_id=assist, shot_distance=dist,
              shot_family=family, score_value=2 * made, **k)


def play(events):
    d = pd.DataFrame(events)
    d[['kind', 'three']] = deep.shots(d).reindex(d.index)[['kind', 'three']]
    d['pts'], d['xp'] = d.score_value.astype(float), 1.
    team = {p: H for p in range(1, 7)} | {p: A for p in range(11, 17)}
    return deep.replay(d.to_dict('records'), team, {H: [1, 2, 3, 4, 5], A: [11, 12, 13, 14, 15]}, H)


def test_換人重砌時間():
    S, pair, _ = play([sub(1, 420, 1, 6), ev(1, 0), ev(2, 720), sub(2, 300, 6, 1), ev(2, 0), ev(3, 0), ev(4, 0)])
    assert S[1]['q1'] == 300 and S[6]['q1'] == 420
    assert S[1]['q2'] == 300 and S[6]['q2'] == 420                # 第二節開波冇人換，照跟上節尾陣容
    assert S[1]['min'] == 300 + 300 + 720 + 720 and S[2]['min'] == 2880
    assert sum(S[p]['min'] for p in range(1, 7)) == 5 * 2880
    assert pair[1, 6][0] == 0 and pair[2, 6][0] == 840 and pair[2, 1][0] == S[1]['min']


def test_節間換咗人靠動作認返():
    S, _, _ = play([ev(1, 0), shot(2, 700, 6), sub(2, 600, 6, 1), ev(2, 0)])     # 第二節開波 6 已經喺場，1 係之後先入
    assert S[6]['q2'] == 120 and S[1]['q2'] == 600


def test_犯規同因犯規離場():
    S, _, _ = play([foul(1, 600, 1), foul(1, 500, 1, 'shooting'), foul(1, 500, 2, 'technical', is_technical=True), sub(1, 490, 1, 6), ev(1, 0), sub(2, 420, 6, 1), ev(2, 0), ev(3, 0), ev(4, 0)])
    assert S[1]['pf'] == 2 and S[2]['pf'] == 0                    # 技術犯規唔計
    assert S[1]['fo'] == 490 + 300                                # 坐到第二節 420 秒先返
    assert S[2]['fo'] == S[6]['fo'] == 0


@pytest.mark.parametrize('events', [
    [foul(1, 500, 1), sub(1, 490, 1, 6)],                                          # 第一節得一犯：正常輪換
    [foul(1, 700, 1), foul(1, 500, 1), sub(1, 400, 1, 6)],                         # 犯完好耐先換
    [foul(3, 700, 1), foul(3, 690, 1), foul(3, 680, 1), foul(3, 670, 1), sub(3, 665, 1, 6)]])      # 下半場唔計
def test_唔係因犯規離場(events):
    assert play([ev(1, 720), *events, ev(4, 0)] if events[0]['period'] == 1 else [ev(1, 0), ev(2, 0), *events, ev(3, 0)])[0][1]['fo'] == 0


def test_雙方犯規兩個人都計():
    S, _, _ = play([foul(1, 500, 1, 'double_personal', athlete_id_2=11), ev(1, 0)])
    assert S[1]['pf'] == S[11]['pf'] == 1


def test_大比數時間():
    S, _, game = play([ev(1, 720), ev(1, 300, home_score=20, away_score=5), sub(1, 100, 1, 6), ev(1, 0)])
    assert game[H] == [200., 0.] and game[A] == [0., 200.]        # 局面睇上一球之後；100 秒嗰行比數係 0，之後就唔算大比數
    assert S[1]['up'] == 200 and S[6]['up'] == 0 and S[11]['dn'] == 200


def test_隊友同場時嘅出手同助攻():
    S, pair, _ = play([shot(1, 700, 1), shot(1, 650, 1, True, assist=2, is_and_one=True), sub(1, 600, 2, 6), shot(1, 500, 1, is_blocked=True), ev(1, 0)])
    assert S[1]['fga'] == 3 and pair[1, 2][1] == 2 and pair[1, 6][1] == 1 and pair[2, 1][2] == 1
    assert S[1]['a1'] == 1 and S[1]['blk'] == 1 and S[2]['ast'] == 1


def test_博到投籃犯規每次只計一次():
    ft = lambda n, kind: ev(1, 500, is_free_throw=True, shooter_player_id=1, athlete_id_1=1, ft_number=n, ft_trip_kind=kind)      # noqa: E731
    S, _, _ = play([ft(1, 'shooting'), ft(2, 'shooting'), ft(1, 'and_one'), ft(1, 'bonus'), ft(2, 'bonus'), ev(1, 0)])
    assert S[1]['fd'] == 2


def frame(rows):
    return pd.DataFrame([{**BASE, 'is_field_goal': True, 'shot_family': 'jump_shot', **r} for r in rows])


def test_三分射入射失認法一樣():
    s = deep.shots(frame([dict(shot_distance=27., text='misses 27-foot step back jumpshot', is_step_back=True), dict(shot_distance=22., coordinate_y=-23., text='misses jumper'),
                          dict(shot_distance=22., coordinate_y=3., text='misses jumper'), dict(shot_distance=25., is_made_shot=True, score_value=2, text='makes jumper'),
                          dict(shot_distance=26., is_made_shot=True, score_value=3, text='makes jumper')]))
    assert s.three.tolist() == [True, True, False, False, True] and s.kind.tolist() == ['pullup', 'catch', 'catch', 'catch', 'catch']


def test_壞座標同壞距離唔會變特徵():
    prev = deep.shots(frame([dict(shot_distance=10., is_made_shot=i % 2 == 0, score_value=2 * (i % 2 == 0)) for i in range(40)]
                            + [dict(shot_distance=25., is_made_shot=i % 4 == 0, score_value=3 * (i % 4 == 0)) for i in range(40)]))
    table = deep.league_table(prev)
    bad = [dict(shot_distance=v, coordinate_y=y) for v, y in ((np.nan, 214748365.), (-214748340., 0.), (214748365., -214748365.), (0., 0.), (95., 23.))]
    s = deep.shots(frame(bad))
    assert s.bad.all() and (s.bin == -1).all() and not s.three.any()
    x = deep.expected(s, table)
    assert np.allclose(x, 1.)                                     # 全部跌返二分平均，冇人攞到怪數
    assert not deep.shots(frame([dict(shot_distance=23., coordinate_y=214748365.)])).three.any()      # 距離啱、座標壞：唔當底角三分
    q = deep.quality(frame(bad))
    assert q['距離缺值'] == .2 and q['距離壞值'] == pytest.approx(.6) and q['零呎跳投'] == .2 and q['座標壞值'] == .4


def test_期望表只睇上一季():
    prev = frame([dict(shot_distance=2., is_made_shot=True, score_value=2)] * 3)
    d = pd.DataFrame([shot(1, 700, 1), ev(1, 0), ev(4, 0)])
    d['game_date'], d['game_play_number'] = pd.Timestamp('2024-01-10'), range(3)
    box = pd.DataFrame([dict(game_id=1, athlete_id=p, team_id=H if p < 10 else A, starter=p % 10 < 6, minutes=20., home_away='home' if p < 10 else 'away',
                             game_date=pd.Timestamp('2024-01-10'), athlete_position_abbreviation='PG') for p in (*range(1, 7), *range(11, 17))])
    t, _ = deep.aggregate(d, box, prev)
    assert t.set_index('player_id').xp[1] == 2. and t.pos.eq('G').all() and t.date.eq('2024-01-10').all()


def test_全明星賽唔入往績(tmp_path, monkeypatch):
    d = pd.DataFrame([{**BASE, 'team_id': t} for t in (0, 30, 31, 111353)])
    assert deep.clean(d).team_id.tolist() == [0, 30]
    box = pd.DataFrame([dict(game_id=1, athlete_id=t, team_id=t, minutes=20., starter=False, game_date='2024-02-18') for t in (30, 31)])
    monkeypatch.setattr(deep.pd, 'read_parquet', lambda path, columns: box if 'player_box' in str(path) else d)
    assert deep.read_season(tmp_path, 2024)[1].team_id.tolist() == [30]


# ---- 賽前特徵 ----
def season(yr, start, games, rng, gid):
    """兩隊各 7 人，逐日一場；回傳（球員行、成對行）。"""
    rows, pairs = [], []
    for i in range(games):
        day = str((pd.Timestamp(start) + pd.Timedelta(days=2 * i)).date())
        for team, ids in ((H, range(1, 8)), (A, range(11, 18))):
            for p in ids:
                m = float(rng.integers(300, 2400))
                fga, three = float(rng.integers(4, 20)), float(rng.integers(1, 4))
                rows.append(dict(game_id=gid + i, date=day, player_id=p, team_id=team, pos='GGFFCGF'[p % 10 - 1], box_min=m / 60, yr=yr, min=m, q1=m / 4, q2=m / 4, q3=m / 4, q4=m / 4,
                                 up=m / 10, dn=m / 20, fo=float(rng.integers(0, 2) * 100), pf=float(rng.integers(0, 6)), fga=fga, made=fga / 2, pts=float(rng.integers(0, 30)), xp=fga * 1.05,
                                 three=three, cs3=float(rng.integers(0, 2)), blk=float(rng.integers(0, 2)), a1=float(rng.integers(0, 2)), fd=float(rng.integers(0, 5)),
                                 ast=float(rng.integers(0, 9)), load=fga + 2, tload=60., g_up=300., g_dn=150.))
                pairs += [dict(game_id=gid + i, date=day, player_id=p, mate_id=q, sec=m * float(rng.uniform(.2, .8)), fga=fga / 4, ast=1.) for q in ids if q != p]
    return rows, pairs


@pytest.fixture
def data():
    rng = np.random.default_rng(1)
    r1, p1 = season(2023, '2022-11-01', 20, rng, 100)
    r2, p2 = season(2024, '2023-11-01', 20, rng, 200)
    a = pd.DataFrame(r1 + r2)
    return a, pd.DataFrame(p1 + p2), a[a.yr == 2024][['date', 'player_id', 'team_id']].reset_index(drop=True)


def corrupt(a, pairs, hit):
    """將某啲場次嘅賽後數全部改到面目全非，連邊個上陣都改。"""
    a, pairs = a.copy(), pairs.copy()
    num = [c for c in a.select_dtypes('number') if c not in ('game_id', 'player_id', 'team_id', 'yr')]
    ids = a.game_id[hit(a)].unique()
    a.loc[a.game_id.isin(ids), num] *= 7.
    pairs.loc[pairs.game_id.isin(ids), ['sec', 'fga', 'ast']] *= 7.
    return a[~(a.game_id.isin(ids) & a.player_id.isin([2, 13]))], pairs[~(pairs.game_id.isin(ids) & (pairs.player_id.isin([2, 13]) | pairs.mate_id.isin([2, 13])))]


def test_同日同未來唔入(data):
    a, pairs, rows = data
    z, _ = deepfeat.build(a, pairs, 2023, rows)
    day = sorted(rows.date.unique())[12]
    now = rows.date == day
    changed, _ = deepfeat.build(*corrupt(a, pairs, lambda x: x.date >= day), 2023, rows[now])
    pd.testing.assert_frame_equal(changed, z[now], check_exact=True)              # 今場同之後點改都冇影響
    before, _ = deepfeat.build(*corrupt(a, pairs, lambda x: (x.date < day) & (x.yr == 2024)), 2023, rows[now])
    assert (before.to_numpy() != z[now].to_numpy()).any(axis=0).all()              # 反證：改往績，每個特徵都郁


def test_截止日重算逐項一樣(data):
    a, pairs, rows = data
    z, _ = deepfeat.build(a, pairs, 2023, rows)
    for day in sorted(rows.date.unique())[1::6]:
        now = rows[rows.date == day]
        cut, _ = deepfeat.build(a, pairs, 2023, now, cut=day)
        pd.testing.assert_frame_equal(cut, z.loc[now.index], check_exact=True)


def test_收縮目標同補值只用上一季(data):
    a, pairs, _ = data
    new = pd.DataFrame([dict(date='2024-02-01', player_id=99, team_id=99)])                        # 未見過嘅人同球隊
    x, miss = deepfeat.build(a, pairs, 2023, new)
    y, _ = deepfeat.build(*corrupt(a, pairs, lambda t: t.yr == 2024), 2023, new)
    pd.testing.assert_frame_equal(x, y, check_exact=True)
    assert miss == 1 and x.notna().all().all() and x.z_rate_sq_catch3[0] == 0


def test_最高球權隊友唔偷睇嗰場(data):
    a, pairs, _ = data
    a = a.assign(mins=a['min'] / 60, date=pd.to_datetime(a.date))
    prior = a[a.yr == 2023]
    m = deepfeat.with_star(a, pairs, prior)
    last = a.date.max()
    b = a.copy()
    b.loc[(b.date == last) & (b.player_id == 5), 'load'] = 1e6                                      # 嗰場先突然爆，唔會令佢變嗰場嘅主將
    pd.testing.assert_series_equal(deepfeat.with_star(b, pairs, prior).smin, m.smin)
    assert (m.off_min >= 0).all() and np.allclose(m.on_fga + m.off_fga, m.fga)


def test_同位置隊友近五場():
    day = lambda i: pd.Timestamp('2024-01-01') + pd.Timedelta(days=i)                               # noqa: E731
    a = pd.DataFrame([dict(date=day(i), game_id=i, team_id=t, player_id=p, pos=pos, mins=m) for i in range(6)
                      for t, p, pos, m in ((H, 1, 'G', 30.), (H, 2, 'G', 20. if i else 50.), (H, 3, 'C', 40.), (A, 4, 'G', 45.)) if (p, i) != (2, 5)])
    g = pd.DataFrame([dict(date=day(6), team_id=H, player_id=p) for p in (1, 2, 3, 77)])
    out = deepfeat.same_position(a, g)
    assert out[:3].tolist() == [20 * 4 / 5, 30., 0.] and np.isnan(out[3])                            # 冇上陣嗰場當 0；新人冇位置 = 缺
    assert np.isnan(deepfeat.same_position(a, g.assign(date=day(0)))).all()                          # 第一日乜都未知


def test_欄名過守門():
    import colab_queue
    assert len(deepfeat.NEW) == len(set(deepfeat.NEW)) == 19 and [len(v) for v in deepfeat.GROUPS.values()] == [6, 9, 4]
    allowed = colab_queue.DOMAIN_COLUMNS['nba'][1]
    for c in deepfeat.NEW:
        assert re.fullmatch(allowed, c) and re.fullmatch(r'z_(rate|minutes|rest|usage|opp|pace)_[a-z0-9_]+', c)
        assert not colab_queue.PRICE_PARTS.search(c) and not colab_queue.PRICE_TOKENS.intersection(c.split('_')) and 'line' not in c.split('_')


def test_禁日同禁欄(data):
    import dev_inventory
    assert set(deep.HOLDOUT) == set(dev_inventory.NBA_HOLDOUT_DAYS) and (dev_inventory.CUTOFF - pd.Timestamp(deep.LAST).date()).days == 1
    days = ['2026-10-28', *deep.HOLDOUT, '2026-11-30', '2026-12-01']
    assert deep.allowed(pd.Series(days)).tolist() == [True, False, False, False, False, True, False]
    assert not deep.BANNED & {*deep.COLS, *deep.BOX}
    a, pairs, rows = data
    with pytest.raises(AssertionError):
        deepfeat.build(a, pairs, 2023, rows.assign(date='2026-11-02'))
    d = pd.DataFrame([{**BASE, 'game_date': x} for x in days])
    assert deep.clean(d).game_date.tolist() == ['2026-10-28', '2026-11-30']


# ---- 判決 ----
def preds(edge, seed=0, days=120):
    """edge = {組: 每季每項嘅改善量（正 = 好咗）}。"""
    rng, rows = np.random.default_rng(seed), []
    for s in judge5.ROWS:
        for k in judge5.STATS:
            n = days * 5
            y, q = rng.integers(0, 2, n), rng.normal(0, .3, n)
            r = dict(game_id=s * 10000 + np.arange(n), player_id=1, stat=k, season=s, date=[f'{s}-{1 + d // 28:02d}-{1 + d % 28:02d}' for d in np.arange(n) // 5], y=y, MIN=20, em=20.)
            for n_ in judge5.NAMES:
                e = edge.get(n_, 0.)
                e = e.get(s, e.get(k, 0.)) if isinstance(e, dict) else e
                p = 1 / (1 + np.exp(-(q + (2 * y - 1) * e)))
                r |= {f'p{j}_{n_}': p for j in range(3)} | {f'nll_{n_}': -np.log(np.where(y, p, 1 - p)), f'em_{n_}': 20.}
            rows.append(pd.DataFrame(r | {f'l{j}': 1 for j in range(3)}))
    return pd.concat(rows, ignore_index=True)


def verdict(edge):
    g = preds(edge)
    judge5.check(g, smoke=True)
    return {a: v[0] for a, v in judge5.judge(judge5.score(g)).items()}


def test_判決三組各自判():
    assert verdict(dict(shotq=.02, rot=0., mate=-.02)) == dict(shotq=True, rot=False, mate=False)


def test_判決要四季同方向同冇一項變差():
    assert not verdict(dict(shotq={2022: .1, 2023: .1, 2024: .1, 2025: -.01, 2026: -.01}))['shotq']
    assert verdict(dict(shotq={2022: .05, 2023: .05, 2024: .05, 2025: .05, 2026: -.001}))['shotq']
    assert not verdict(dict(shotq={'PTS': .1, 'REB': .1, 'AST': .1, 'FG3M': -.01}))['shotq']


def test_holm():
    assert judge5.holm(dict(a=.01, b=.02, c=.04)) == dict(a=True, b=True, c=True)
    assert judge5.holm(dict(a=.02, b=.01, c=.03)) == dict(b=True, a=True, c=True)
    assert judge5.holm(dict(a=.02, b=.03, c=.001)) == dict(c=True, a=True, b=True)
    assert judge5.holm(dict(a=.03, b=.03, c=.001)) == dict(c=True, a=False, b=False)


def test_唔齊就唔判():
    g = preds({})
    for bad in (g, pd.concat([g, g[:1]]), g.assign(p0_rot=np.nan), g.assign(p1_mate=1.5)):
        with pytest.raises(SystemExit):
            judge5.check(bad, smoke=bad is not g)


def test_入球得分優先於文字():
    s = deep.shots(frame([dict(shot_distance=25., is_made_shot=True, score_value=2, text='makes three point jumper')]))
    assert not s.three.iloc[0] and s.pts.iloc[0] == 2


def test_換人衝突必須拒絕():
    with pytest.raises(ValueError):
        play([sub(1, 600, 1, 6), sub(1, 500, 1, 6), ev(1, 0)])


def test_判決同一球員場次四項一致():
    g = preds({}, days=2)
    g.loc[g.index[0], 'player_id'] = 999
    with pytest.raises(SystemExit):
        judge5.check(g, smoke=True)


def test_校準失敗唔可用參數():
    import ast
    from types import SimpleNamespace
    path = HERE / 'train_d.py'
    node = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'calibrate')
    scope = {'np': np, 'minimize': lambda *a, **k: SimpleNamespace(success=False, x=np.array([0., 1., 1.5, .3]), fun=1., message='failed')}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), scope)
    with pytest.raises(ValueError):
        scope['calibrate'](np.array([1]), np.array([1.]))


def test_官方零分鐘但逐球有上陣仍保留(tmp_path, monkeypatch):
    d = pd.DataFrame([{**BASE, 'game_id': 1, 'team_id': 1, 'sub_in_player_id': 6}])
    b = pd.DataFrame([dict(game_id=1, athlete_id=p, team_id=1, minutes=0., starter=False, game_date='2024-01-10') for p in (6, 7)])
    monkeypatch.setattr(deep.pd, 'read_parquet', lambda path, columns: b if 'player_box' in str(path) else d)
    assert deep.read_season(tmp_path, 2024)[1].athlete_id.tolist() == [6]


def test_判決共用分鐘必須一致():
    g = preds({}, days=2)
    g.loc[g.index[0], 'em_rot'] += 1
    with pytest.raises(SystemExit):
        judge5.check(g, smoke=True)


def test_名單外出手或助攻必須拒絕():
    for event in (shot(1, 700, 77), shot(1, 700, 1, True, assist=77)):
        with pytest.raises(ValueError):
            play([event, ev(1, 0)])


def test_配搭出手助攻同場次完整性():
    S, pairs, _ = play([shot(1, 700, 1, True, assist=2), ev(1, 0)])
    a = pd.DataFrame([dict(game_id=1, player_id=p, **q) for p, q in S.items()])
    pp = pd.DataFrame([dict(game_id=1, player_id=p, mate_id=m, sec=v[0], fga=v[1], ast=v[2]) for (p, m), v in pairs.items()])
    deepfeat.validate_pairs(a, pp)
    for col, player in [('fga', 1), ('ast', 2)]:
        bad = pp.copy()
        bad.loc[bad.player_id == player, col] = 0
        with pytest.raises(ValueError):
            deepfeat.validate_pairs(a, bad)
    with pytest.raises(ValueError):
        deepfeat.validate_pairs(a, pp.iloc[0:0])
