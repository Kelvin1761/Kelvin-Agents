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


# ---- 場次核對表：三張表聯集，每場 ok／excluded，唔靜靜消失、唔中止成季 ----
def tables(gid, events=(), st=2, date='2024-01-10', home=H, ends=(1, 2, 3, 4), mins=None, names=None, starters=None, official=None):
    """一場三張表。主隊 1–6、客隊 11–16；正選 1–5／11–15，官方預設正選 48 分鐘、後備 0。official = {球員: (出手, 入)}（多咗嘅舊第三格唔用）。"""
    ids = [*range(1, 7), *range(11, 17)]
    team = {p: home if p < 10 else A for p in ids}
    rows = sorted([*events, *(ev(p, 0) for p in ends)], key=lambda x: (x['period'], -x['start_quarter_seconds_remaining']))
    p = pd.DataFrame(rows).assign(game_id=gid, game_date=date, season_type=st)
    p['game_play_number'] = range(len(p))
    first = set(starters or [q for q in ids if q % 10 <= 5])
    b = pd.DataFrame([dict(game_id=gid, season_type=st, athlete_id=q, athlete_display_name=(names or {}).get(q, f'P{q}'), team_id=team[q], starter=q in first,
                           minutes=(mins or {}).get(q, 48. if q % 10 <= 5 else 0.), home_away='home' if q < 10 else 'away', game_date=date, athlete_position_abbreviation='PG',
                           **dict(zip(deep.OFFICIAL[:2], (official or {}).get(q, (0, 0)))), three_point_field_goals_attempted=((official or {}).get(q, (0, 0, 0)) + (0, 0))[2], three_point_field_goals_made=((official or {}).get(q, (0, 0, 0, 0)) + (0, 0, 0))[3]) for q in ids])
    c = pd.DataFrame([dict(game_id=gid, season_type=st, team_id=t, game_date=date) for t in (home, A)])
    return p, b, c


def season_of(*games):
    return [pd.concat(x, ignore_index=True) for x in zip(*games)]


HEAVE = dict(dist=60., family='jump_shot', is_end_period_heave=True)


def test_每種異常只剔嗰場_其他照入():
    p1, b1, c1 = tables(1, [shot(1, 700, 1, True)], official={1: (1, 1, 0)})
    p2, _, _ = tables(2)                                                                # 球員表同球隊表一齊缺（覆核第 1 項）
    _, b3, c3 = tables(3)                                                               # 缺逐球
    _, b4, _ = tables(4)                                                                # 球隊表缺、球員表有
    games = [(p1, b1, c1), (p2, b1.iloc[:0], c1.iloc[:0]), (p1.iloc[:0], b3, c3), (tables(4)[0], b4, c1.iloc[:0]),
             tables(5, st=deep.PLAYIN), tables(6, [sub(2, 600, 0, 6)]), tables(7, [sub(1, 600, 1, 6), sub(1, 500, 1, 6)]), tables(8, names={6: 'P1'}),
             tables(9, [shot(1, 700, 1)]), tables(10, ends=(1, 2, 3)), tables(11, mins={6: 40., 1: 8.}), tables(12, home=31),
             tables(13, [ev(4, 63)], ends=(1, 2, 3)), tables(14, mins={q: 53. for q in (1, 2, 3, 4, 5)}), tables(15, starters=[1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 15])]
    t, pairs, L, s = deep.run(*season_of(*games))
    why = dict(zip(L.game_id, L.reason))
    assert len(L) == 15 and L.game_id.is_unique                                         # 冇一場靜靜消失
    assert why == {1: '', 2: '缺表', 3: '缺表', 4: '缺表', 5: '附加賽', 6: '換人ID0', 7: '陣容衝突', 8: '同場重複身份', 9: '官方出手對唔上',
                   10: '缺節', 11: '官方分鐘對唔上', 12: '表演賽', 13: '截斷', 14: '缺節', 15: '正選唔係五人'}
    assert L.set_index('game_id').detail[2] == '球員表、球隊表' and L.set_index('game_id').detail[3] == '逐球'
    assert set(t.game_id) == set(pairs.game_id) == set(s.game_id) == {1} and (L.status == 'ok').sum() == 1
    deepfeat.validate_pairs(t, pairs)


def test_官方零分鐘但逐球有上陣仍保留():
    t, _, L, _ = deep.run(*tables(1, [sub(4, 10, 1, 6)]))                               # 6 官方 0 分鐘、最後 10 秒先入
    assert L.status.tolist() == ['ok'] and 6 in set(t.player_id) and 16 not in set(t.player_id)


def test_個人出手以官方為準_超遠投():
    one = [shot(1, 1, 1, **HEAVE)]
    t, _, L, s = deep.run(*tables(1, one))                                              # 官方冇計：唔當出手（覆核第 4 項）
    assert L.status.tolist() == ['ok'] and t.set_index('player_id').fga[1] == 0 and s.empty
    t, _, L, s = deep.run(*tables(1, one, official={1: (1, 0, 1)}))                     # 官方有計：照計
    assert L.status.tolist() == ['ok'] and t.set_index('player_id').fga[1] == 1 and len(s) == 1
    _, _, L, _ = deep.run(*tables(1, [*one, shot(2, 1, 1, **HEAVE)], official={1: (1, 0, 1)}))   # 計一個唔計一個：解釋唔到，剔
    assert L.reason.tolist() == ['官方出手對唔上']


def test_期望表只睇上一季():
    prev = deep.shots(frame([dict(shot_distance=2., is_made_shot=True, score_value=2)] * 3)).assign(game_date='2023-01-01', season=2023)
    t, _, L, s = deep.run(*tables(1, [shot(1, 700, 1)], official={1: (1, 0, 0)}))
    t = deep.with_xp(t, s, prev, 2024)
    assert t.set_index('player_id').xp[1] == 2. and t.pos.eq('G').all() and t.date.eq('2024-01-10').all() and (t.box_min[t.player_id == 1] == 48).all()


def test_剔場上限只計常規賽():
    row = lambda gid, st, status, reason: dict(game_id=gid, date='2024-01-10', season_type=st, status=status, reason=reason, detail='')    # noqa: E731
    ok = [row(i, 2, 'ok', '') for i in range(97)]
    side = [row(200 + i, 5, 'excluded', '附加賽') for i in range(10)] + [row(300 + i, 2, 'excluded', '表演賽') for i in range(5)] + [row(400 + i, 3, 'excluded', '缺節') for i in range(5)]
    deep.cap(pd.DataFrame(ok + [row(100 + i, 2, 'excluded', '缺表') for i in range(3)] + side), 2024)           # 3/100：過
    with pytest.raises(SystemExit, match='缺表'):
        deep.cap(pd.DataFrame(ok[1:] + [row(100 + i, 2, 'excluded', '缺表') for i in range(4)] + side), 2024)   # 4/100：成季停並列原因


def test_禁日唔入核對表(monkeypatch, tmp_path):
    p, b, c = season_of(tables(1, date='2026-10-28'), tables(2, date='2026-11-02'), tables(3, date='2026-12-01'))
    monkeypatch.setattr(deep, 'read', lambda path, cols: p if 'play_by_play' in str(path) else b if 'player_box' in str(path) else c)
    assert deep.run(*deep.tables(tmp_path, 2027))[2].date.tolist() == ['2026-10-28']


def test_舊季冇超遠投欄當冇(tmp_path):
    pd.DataFrame(dict(game_id=[1])).to_parquet(tmp_path / 'x.parquet')
    assert deep.read(tmp_path / 'x.parquet', ['game_id', 'is_end_period_heave']).is_end_period_heave.tolist() == [False]


def test_單場空值只剔嗰場_唔中止成季():
    ok = tables(1, [shot(1, 700, 1)], official={1: (1, 0)})
    p2 = tables(2)[0]
    p2.loc[0, 'period'] = np.nan                                                        # 覆核第 2 項：以前 replay() int(NaN) 中止成季
    b3 = tables(3)[1].astype({'team_id': float})
    b3.loc[0, 'team_id'] = np.nan
    b4 = tables(4)[1].astype({'athlete_id': float})
    b4.loc[0, 'athlete_id'] = np.nan
    p5 = tables(5)[0]
    p5['game_date'] = None                                                              # 逐球冇日期：留低入核對表，剔場
    games = [ok, (p2, *tables(2)[1:]), (tables(3)[0], b3, tables(3)[2]), (tables(4)[0], b4, tables(4)[2]), (p5, *tables(5)[1:])]
    x = season_of(*games)
    t, _, L, _ = deep.run(deep.clean(x[0]), *x[1:])
    assert dict(zip(L.game_id, L.reason)) == {1: '', 2: '缺值', 3: '缺值', 4: '缺值', 5: '缺值'}
    assert set(t.game_id) == {1}
    again = deep.run(deep.clean(x[0]), *x[1:])[2]                                       # 重跑：核對表一模一樣
    pd.testing.assert_frame_equal(L, again)


def test_表演賽缺表都係表演賽_唔計常規賽剔場():
    p, b, c = tables(1, home=31)
    L = deep.run(*season_of((p, b, c.iloc[:0]), tables(2)))[2]
    assert dict(zip(L.game_id, L.reason)) == {1: '表演賽', 2: ''}                      # 覆核第 3 項：以前先報缺表
    deep.cap(pd.concat([L] + [L[L.game_id == 2].assign(game_id=i) for i in range(3, 30)]), 2024)     # 1 場表演賽唔計：0% 過


def test_同名球員只喺同隊先當重複身份():
    _, _, L, _ = deep.run(*season_of(tables(1, names={11: 'P1'}), tables(2, names={2: 'P1'}), tables(3, names={16: 'P11'})))
    assert dict(zip(L.game_id, L.reason)) == {1: '', 2: '同場重複身份', 3: '同場重複身份'}   # 覆核第 4 項：兩隊同名真人唔誤剔；同隊後備同名照剔
    assert L.set_index('game_id').detail[2] == '[1, 2]'


def test_接球三分分子分母同一套認法():
    miss3 = shot(1, 700, 1, dist=26., family='jump_shot', text='misses 26-foot jumper')      # 射失三分文字冇寫：逐球靠距離認
    t, _, L, s = deep.run(*tables(1, [miss3], official={1: (1, 0, 1)}))
    assert L.status.tolist() == ['ok']
    t = deep.with_xp(t, s, s.assign(game_date='2023-01-01', season=2023), 2024).set_index('player_id')
    assert t.three[1] == t.cs3[1] == 1 and (t.cs3 <= t.three).all()                       # 覆核第 5 項：唔再一邊官方一邊逐球


def test_位置對照同底表一樣():
    import ast
    tree = ast.parse((HERE.parent / 'nba_player_distribution_20261224/build.py').read_text())
    pos = next(n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'POS' for t in n.targets))
    assert ast.literal_eval(pos.value) == deep.POS


def test_剔場上限照印季後賽剔場(capsys):
    row = lambda gid, st, status: dict(game_id=gid, date='2024-05-01', season_type=st, status=status, reason='' if status == 'ok' else '缺節', detail='')   # noqa: E731
    deep.cap(pd.DataFrame([row(i, 2, 'ok') for i in range(10)] + [row(100 + i, 3, 'excluded') for i in range(4)] + [row(200, 3, 'ok')]), 2024)
    assert '季後賽剔 4/5' in capsys.readouterr().out                                   # 覆核第 6 項：唔計上限（任務字面），但唔會靜靜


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
    z, *_ = deepfeat.build(a, pairs, 2023, rows)
    day = sorted(rows.date.unique())[12]
    now = rows.date == day
    changed, *_ = deepfeat.build(*corrupt(a, pairs, lambda x: x.date >= day), 2023, rows[now])
    pd.testing.assert_frame_equal(changed, z[now], check_exact=True)              # 今場同之後點改都冇影響
    before, *_ = deepfeat.build(*corrupt(a, pairs, lambda x: (x.date < day) & (x.yr == 2024)), 2023, rows[now])
    assert (before.to_numpy() != z[now].to_numpy()).any(axis=0).all()              # 反證：改往績，每個特徵都郁


def test_截止日重算逐項一樣(data):
    a, pairs, rows = data
    z, *_ = deepfeat.build(a, pairs, 2023, rows)
    for day in sorted(rows.date.unique())[1::6]:
        now = rows[rows.date == day]
        cut, *_ = deepfeat.build(a, pairs, 2023, now, cut=day)
        pd.testing.assert_frame_equal(cut, z.loc[now.index], check_exact=True)


def test_收縮目標同補值只用上一季(data):
    a, pairs, _ = data
    new = pd.DataFrame([dict(date='2024-02-01', player_id=99, team_id=99)])                        # 未見過嘅人同球隊
    x, miss, fresh = deepfeat.build(a, pairs, 2023, new)
    y, *_ = deepfeat.build(*corrupt(a, pairs, lambda t: t.yr == 2024), 2023, new)
    pd.testing.assert_frame_equal(x, y, check_exact=True)
    assert miss == fresh == 1 and x.notna().all().all() and x.z_rate_sq_catch3[0] == 0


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
def raw(edge, seed=0, days=120):
    """train_d.py 齊三組時嘅輸出格式（base、三組、s）。edge = {組: 每季每項嘅改善量（正 = 好咗）}。"""
    rng, rows = np.random.default_rng(seed), []
    for s in judge5.ROWS:
        for k in judge5.STATS:
            n = days * 5
            y, q = rng.integers(0, 2, n), rng.normal(0, .3, n)
            r = dict(game_id=s * 10000 + np.arange(n), player_id=1, stat=k, season=s, date=[f'{s}-{1 + d // 28:02d}-{1 + d % 28:02d}' for d in np.arange(n) // 5], y=y, MIN=20, em=20.)
            for n_ in ('base', *judge5.ARMS, 's'):
                e = edge.get(n_, 0.)
                e = e.get(s, e.get(k, 0.)) if isinstance(e, dict) else e
                p = 1 / (1 + np.exp(-(q + (2 * y - 1) * e)))
                r |= {f'p{j}_{n_}': p for j in range(3)} | {f'nll_{n_}': -np.log(np.where(y, p, 1 - p))} | ({f'em_{n_}': 20.} if n_ in judge5.ARMS else {})
            rows.append(pd.DataFrame(r | {f'l{j}': 1 for j in range(3)}))
    return pd.concat(rows, ignore_index=True)


def split(g):
    """拆返兩單：up_a（shotq＋mate）、up_b（rot），第二單打亂次序。"""
    return g.drop(columns=[c for c in g if c.endswith('_rot')]), g.drop(columns=[c for c in g if c.endswith(('_shotq', '_mate'))]).sample(frac=1, random_state=0)


def preds(edge, seed=0, days=120):
    return judge5.merge(split(raw(edge, seed, days)))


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


def test_零秒換人出手配搭對稱():
    S, pairs, _ = play([ev(1, 0), ev(2, 0), ev(3, 0), sub(4, 0, 1, 6), shot(4, 0, 6)])
    a = pd.DataFrame([dict(game_id=1, player_id=p, **q) for p, q in S.items()])
    pp = pd.DataFrame([dict(game_id=1, player_id=p, mate_id=m, sec=v[0], fga=v[1], ast=v[2]) for (p, m), v in pairs.items()])
    deepfeat.validate_pairs(a, pp)


def test_底固定全部二十三項():
    import ast
    tree = ast.parse((HERE / 'train_d.py').read_text())
    base = next(n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'BASE_SET' for t in n.targets))
    assert ast.literal_eval(base.value) == 'full'


def test_球權理論平手唔受聯盟浮點尾差影響():
    rows = pd.DataFrame([dict(player_id=1, date=pd.Timestamp('2024-01-01'), game_id=1, load=20., tload=100.),
                         dict(player_id=2, date=pd.Timestamp('2024-01-01'), game_id=1, load=2., tload=10.)])
    prior = pd.DataFrame([dict(load=20.000000000000004, tload=100.)])
    result = deepfeat.rolling(rows, 'player_id', {'use': ('load', 'tload', 200, 10)}, prior, {'use': .2})
    assert result.use.iloc[0] == result.use.iloc[1]


def test_主差改善但其他門檻失敗唔應顯示樣本分唔到():
    assert judge5.verdict_label(False, (-.01, -.02, -.005, .001)) == '未過其他門檻'


def test_第一節後備冇換入不能取代官方正選():
    with pytest.raises(ValueError, match='正選'):
        play([shot(1, 700, 6), ev(1, 0)])
    assert play([shot(1, 700, 1), sub(1, 600, 1, 6), shot(1, 500, 6), ev(1, 0)])[0][6]['fga'] == 1


def test_犯規離場只計指定犯數同時間邊界():
    events = [foul(1, 600, 1), foul(1, 550, 1), foul(1, 500, 1), sub(1, 490, 1, 6), ev(1, 0)]
    assert play(events)[0][1]['fo'] == 0
    events = [foul(1, 600, 1), foul(1, 500, 1), sub(1, 470, 1, 6), ev(1, 0)]
    assert play(events)[0][1]['fo'] == 470


def test_上節犯規唔觸發因犯規離場():
    events = [foul(1, 500, 1), foul(1, 300, 1), foul(1, 2, 1), ev(1, 0), sub(2, 710, 1, 6), ev(2, 0)]
    S, _, _ = play(events)
    assert S[1]['fo'] == 0


# ---- 換隊、分包、合併 ----
def test_換隊後配搭重計(data):
    a, pairs, rows = data
    r = rows[rows.player_id == 1].tail(1)
    x, _, f0 = deepfeat.build(a, pairs, 2023, r)
    y, _, f1 = deepfeat.build(a, pairs, 2023, r.assign(team_id=A))
    assert f0 == 0 and f1 == 1                                                          # 新隊未有往績
    for c in ('z_minutes_mt_star', 'z_rate_mt_dfga', 'z_rate_mt_dast', 'z_minutes_mt_samepos'):
        assert x[c].iloc[0] != y[c].iloc[0], c
    pd.testing.assert_frame_equal(x[[*deepfeat.SHOT, *deepfeat.ROT]], y[[*deepfeat.SHOT, *deepfeat.ROT]])     # 個人往績唔跟隊


def small_table(path, years=(2023, 2024)):
    for y in years:
        f = pd.DataFrame([dict(game_id=y * 10 + i, date=f'{y}-01-1{i}', player_id=i, team_id=1, z_minutes_s=20.123456, z_rate_s_pts=.512341, **{c: .1234567 for c in deepfeat.NEW})
                          for i in range(3)])
        f.to_csv(path / f'feat.{y}.csv', index=False)
        pd.DataFrame([dict(game_id=g, player_id=p, stat=s, y=k) for g, p in zip(f.game_id, f.player_id)
                      for k, s in enumerate(['MIN', 'PTS', 'REB', 'AST', 'FG3M'])]).to_csv(path / f'label.{y}.csv', index=False)


def test_分包有齊底同指定組_唔截季(tmp_path, monkeypatch):
    import gzip, pack_d
    small_table(tmp_path)
    monkeypatch.setattr(pack_d, 'YEARS', (2023, 2024))
    monkeypatch.setattr(pack_d, 'verify_features', lambda *args: None)
    pack_d.pack(tmp_path, tmp_path / 'a', ['shotq', 'mate'], tmp_path)
    with gzip.open(tmp_path / 'a/nba.00.csv.gz', 'rt') as s:
        got = pd.read_csv(s)
    assert len(got) == 6 and 'stat' not in got and got.y.eq('0|1|2|3|4').all() and sorted(got.date)[0] == '2023-01-10'
    assert {c for c in got if c.startswith('z_')} == {'z_minutes_s', 'z_rate_s_pts', *deepfeat.GROUPS['shotq'], *deepfeat.GROUPS['mate']}
    assert got.z_rate_s_pts.eq(.51234).all() and got.z_rate_sq_xpts.eq(.123).all()       # 格式照舊 pack.py
    monkeypatch.setattr(pack_d, 'FILES', 1)
    monkeypatch.setattr(pack_d, 'CAP', 300)
    with pytest.raises(SystemExit, match='唔截季'):
        pack_d.pack(tmp_path, tmp_path / 'b', ['rot'], tmp_path)
    assert not (tmp_path / 'b').exists()


def test_判決合併分單預測_每組同自己嗰單嘅底比():
    g = raw({})
    one, two = split(g)
    m = judge5.merge([one, two])
    judge5.check(m, smoke=True)
    want = g.sort_values(['game_id', 'player_id', 'stat'], kind='stable').reset_index(drop=True)
    for a in judge5.ARMS:                                                               # 正常：每組帶住自己嗰單嘅底，數一格唔變
        assert np.array_equal(m[f'p0_{a}'], want[f'p0_{a}']) and np.array_equal(m[f'nll_base_{a}'], want.nll_base) and np.array_equal(m[f'em_base_{a}'], want.em)
    # GPU 尾差（覆核第 1 項）：rot 單嘅底同 up_a 單差 1e-5，照合併，rot 用自己嗰單嘅底
    two = two.assign(p0_base=two.p0_base + 1e-5, em=two.em + 1e-5)
    m = judge5.merge([one, two])
    judge5.check(m, smoke=True)
    assert np.allclose(m.p0_base_rot - m.p0_base_shotq, 1e-5) and m.p0_base_mate.equals(m.p0_base_shotq)
    for bad in ([one, one], [one, two.assign(p0_shotq=.5)], [one]):                    # 組重疊、同一組兩單都有、三組唔齊
        with pytest.raises(SystemExit):
            judge5.merge(bad)
    for bad in (two.assign(l0=two.l0 + (two.index == two.index[0])), two.iloc[1:], pd.concat([two, two.iloc[:1]])):   # 線唔同、少行、重複行
        with pytest.raises(SystemExit):
            judge5.merge([one, bad])


def test_日期矛盾同零分鐘出手同缺場次編號():
    p, b, c = tables(1)
    b.loc[b.index[0], 'game_date'] = '2024-01-05'
    assert deep.run(p, b, c)[2].iloc[0].reason == '日期矛盾'
    p, b, c = tables(1, official={6: (1, 1)})
    assert deep.run(p, b, c)[2].iloc[0].reason == '官方出手對唔上'
    p.loc[p.index[0], 'game_id'] = np.nan
    with pytest.raises(ValueError, match='game_id'):
        deep.run(p, b, c)


def test_官方三分矛盾要剔場():
    p, b, c = tables(1, [shot(1, 700, 1, True)], official={1: (1, 1)})
    b['three_point_field_goals_attempted'] = 0
    b['three_point_field_goals_made'] = 0
    b.loc[b.athlete_id == 1, 'three_point_field_goals_attempted'] = 1
    b.loc[b.athlete_id == 1, 'three_point_field_goals_made'] = 1
    assert deep.run(p, b, c)[2].iloc[0].reason == '官方三分對唔上'


def test_保存標記阻止失敗重跑及中斷(tmp_path):
    for name in deep.files_for(2011):
        (tmp_path / name).write_text('上季成功')
    deep.seal(tmp_path, 2011)
    for name in deep.files_for(2012):
        (tmp_path / name).write_text('第一次成功')
    deep.seal(tmp_path, 2012)
    deep.verify(tmp_path, 2012)
    (tmp_path / 'games.2012.csv').write_text('重跑失敗')
    with pytest.raises(ValueError, match='未完成或已變'):
        deep.verify(tmp_path, 2012)
    (tmp_path / 'done.2012.json').unlink()
    with pytest.raises(FileNotFoundError):
        deep.verify(tmp_path, 2012)
    deep.seal(tmp_path, 2012)
    deep.verify(tmp_path, 2012)


def test_零分鐘出手同缺場次編號():
    p, b, c = tables(1, official={6: (1, 1)})
    assert deep.run(p, b, c)[2].iloc[0].reason == '官方出手對唔上'
    p.loc[p.index[0], 'game_id'] = np.nan
    with pytest.raises(ValueError, match='game_id'):
        deep.run(p, b, c)


def test_早季三分文字同官方一致():
    p, b, c = tables(1, [shot(1, 700, 1, dist=24., family='jump_shot', text='misses 24-foot jumper')], official={1: (1, 0, 0, 0)})
    _, _, ledger, s = deep.run(p, b, c)
    assert ledger.status.tolist() == ['ok'] and not s.three.any()


def test_官方出手缺值唔當零():
    p, b, c = tables(1)
    b.loc[b.athlete_id == 1, 'field_goals_attempted'] = np.nan
    assert deep.run(p, b, c)[2].reason.tolist() == ['缺值']


def test_禁日包含時間(monkeypatch):
    monkeypatch.setattr(deep, 'HOLDOUT', ('2024-01-10',))
    assert deep.allowed(pd.Series(['2024-01-09 23:59:59', '2024-01-10 12:00:00', '2024-01-11 00:00:00'])).tolist() == [True, False, True]


def test_上季重跑會令下季標記失效(tmp_path):
    for year in (2011, 2012):
        for name in deep.files_for(year):
            (tmp_path / name).write_text(str(year))
        deep.seal(tmp_path, year)
    deep.verify(tmp_path, 2012)
    (tmp_path / 'shot.2011.parquet').write_text('新出手')
    deep.seal(tmp_path, 2011)
    with pytest.raises(ValueError, match='上季'):
        deep.verify(tmp_path, 2012)


def test_讀取期間重跑要等(tmp_path):
    import threading
    started, entered = threading.Event(), threading.Event()
    def writer():
        started.set()
        with deep.locked(tmp_path, True):
            entered.set()
    with deep.locked(tmp_path, False):
        t = threading.Thread(target=writer)
        t.start()
        assert started.wait(2) and not entered.wait(.1)
    t.join(2)
    assert entered.is_set() and not t.is_alive()


def test_空名單同上陣證據():
    p, b, c = tables(1)
    b.loc[b.athlete_id == 6, deep.OFFICIAL] = np.nan
    assert deep.run(p, b, c)[2].status.tolist() == ['ok']
    p, b, c = tables(1, [sub(4, 10, 1, 6)])
    b.loc[b.athlete_id == 6, deep.OFFICIAL] = np.nan
    assert deep.run(p, b, c)[2].reason.tolist() == ['缺值']


def test_三分逐人選認法():
    events = [shot(1, 700, 1, dist=24., family='jump_shot', text='misses 24-foot jumper'),
              shot(1, 600, 2, dist=27., family='jump_shot', text='misses 27-foot jumper')]
    p, b, c = tables(1, events, official={1: (1, 0, 0, 0), 2: (1, 0, 1, 0)})
    _, _, ledger, s = deep.run(p, b, c)
    assert ledger.status.tolist() == ['ok'] and s.three.tolist() == [False, True]


def test_時間戳同日唔入(data):
    a, pairs, rows = data
    day = sorted(rows.date.unique())[12]
    now = rows[rows.date == day].copy()
    now['date'] += ' 12:00:00'
    before, *_ = deepfeat.build(a, pairs, 2023, now)
    a = a.copy()
    a.loc[(a.date == day) & (a.player_id == 1), 'pf'] += 1
    after, *_ = deepfeat.build(a, pairs, 2023, now)
    pd.testing.assert_frame_equal(before, after)


def test_重跑聚合後唔准打包舊特徵(tmp_path, monkeypatch):
    import pack_d
    table, agg = tmp_path / 'table', tmp_path / 'agg'
    table.mkdir(); agg.mkdir()
    small_table(table)
    monkeypatch.setattr(pack_d, 'YEARS', (2023, 2024))
    monkeypatch.setattr(deep, 'verify', lambda out, y: None)
    for y in (2022, 2023, 2024):
        (agg / f'done.{y}.json').write_text('原版')
    for y in (2023, 2024):
        deepfeat.seal_features(agg, table, y)
    pack_d.pack(table, tmp_path / 'first', ['rot'], agg)
    (agg / 'done.2023.json').write_text('重跑')
    with pytest.raises(ValueError, match='特徵.*重跑'):
        pack_d.pack(table, tmp_path / 'second', ['rot'], agg)


def test_後備席技犯唔當上陣():
    p, b, c = tables(1, [foul(1, 500, 6, 'technical', is_technical=True)])
    b.loc[b.athlete_id == 6, deep.OFFICIAL] = np.nan
    assert deep.run(p, b, c)[2].status.tolist() == ['ok']


def test_打包缺整季要停(tmp_path, monkeypatch):
    import pack_d
    small_table(tmp_path, (2023,))
    monkeypatch.setattr(pack_d, 'YEARS', (2023, 2024), raising=False)
    monkeypatch.setattr(pack_d, 'verify_features', lambda *args: None)
    with pytest.raises(ValueError, match='缺.*季'):
        pack_d.pack(tmp_path, tmp_path / 'out', ['rot'], tmp_path)


def test_特徵寫入入口用獨佔鎖():
    import ast
    tree = ast.parse((HERE / 'deepfeat.py').read_text())
    guard = next(n for n in tree.body if isinstance(n, ast.If) and isinstance(n.test, ast.Compare))
    ctx = next(n for n in guard.body if isinstance(n, ast.With)).items[0].context_expr
    assert isinstance(ctx.args[1], ast.Constant) and ctx.args[1].value is True


def test_逐離場唔證明上陣或開節():
    p, b, c = tables(1, [ev(4, 600, athlete_id_1=6, type_text='Ejection')])
    b.loc[b.athlete_id == 6, deep.OFFICIAL] = np.nan
    assert deep.run(p, b, c)[2].status.tolist() == ['ok']
    assert play([ev(4, 600, athlete_id_1=6, type_text='Ejection'), ev(4, 0)])[0][6]['min'] == 0


def test_賽事類型矛盾要剔場():
    for first, second in [(2, 5), (5, 2)]:
        p, b, c = tables(1, st=first)
        b['season_type'] = second
        result = deep.run(p, b, c)[2]
        assert result.reason.tolist() == ['賽事類型矛盾']
        assert result.season_type.isna().all()
        with pytest.raises(SystemExit):
            deep.cap(result, 2024)


def test_上季日期唔可到目標日(data):
    a, pairs, rows = data
    for day in [rows.date.min(), '2024-12-01', None]:
        bad = a.copy()
        bad.loc[bad.yr == 2023, 'date'] = day
        with pytest.raises((ValueError, AssertionError)):
            deepfeat.build(bad, pairs, 2023, rows)


def test_上季出手表日期不得到今場():
    t, _, _, s = deep.run(*tables(1, [shot(1, 700, 1)], official={1: (1, 0, 0)}))
    prev = s.assign(game_date='2024-01-09', season=2023)
    a = deep.with_xp(t, s, prev, 2024)
    pd.testing.assert_frame_equal(a, deep.with_xp(t, s, prev, 2024))
    for bad in [prev.assign(game_date='2024-01-10'), prev.assign(game_date='2025-01-01'),
                prev.assign(game_date=None), prev.assign(season=2024), prev.iloc[:0]]:
        with pytest.raises(ValueError):
            deep.with_xp(t, s, bad, 2024)


def test_上季出手缺賽季唔准過():
    t, _, _, s = deep.run(*tables(1, [shot(1, 700, 1)], official={1: (1, 0, 0)}))
    prev = s.assign(game_date='2024-01-09', season=pd.Series([pd.NA], dtype='Int64'))
    with pytest.raises(ValueError):
        deep.with_xp(t, s, prev, 2024)


def test_換人同出手矛盾只剔一場():
    x = sub(1, 420, 1, 6) | {'is_field_goal': True, 'shooter_player_id': 1}
    p, b, c = tables(1, [x], official={1: (1, 0)}, mins={1: 5, 6: 43})
    good = tables(2)
    ledger = deep.run(*(pd.concat([a, z]) for a, z in zip((p, b, c), good)))[2]
    assert ledger.set_index('game_id').loc[1, 'status'] == 'excluded'
    assert ledger.set_index('game_id').loc[2, 'status'] == 'ok'


def test_格式異常只剔一場():
    for field, value in [('game_date', '2024-99-01'), ('period', float('inf'))]:
        p, b, c = tables(1)
        p[field] = p[field].astype(object)
        p.loc[p.index[0], field] = value
        p = deep.clean(p)
        good = tables(2)
        ledger = deep.run(*(pd.concat([a, z]) for a, z in zip((p, b, c), good)))[2].set_index('game_id')
        assert ledger.loc[1, 'status'] == 'excluded'
        assert ledger.loc[2, 'status'] == 'ok'


def test_分單殘缺重疊組欄要拒收():
    import judge5
    a = pd.DataFrame({k: [1] for k in judge5.KEY} | {f'{k}_shotq': [0.5] for k in ('p0', 'p1', 'p2', 'nll', 'em')})
    b = pd.DataFrame({k: [1] for k in judge5.KEY} | {f'{k}_rot': [0.5] for k in ('p0', 'p1', 'p2', 'nll', 'em')} | {'p1_shotq': [0.5]})
    for g in (a, b):
        for k in judge5.OWN:
            g[k] = 0.5
    with pytest.raises(SystemExit, match='組欄'):
        judge5.merge([a, b])


def test_由最新季逆序選季同重跑(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(deep, 'tables', lambda src, y: (y,))
    def fake_run(y):
        seen.append(y)
        n = 4 if y == 2024 else 3
        ledger = pd.DataFrame([dict(game_id=i, season_type=2, status='excluded' if i < n else 'ok', reason='缺表' if i < n else '') for i in range(100)])
        return None, None, ledger, None
    monkeypatch.setattr(deep, 'run', fake_run)
    for _ in range(2):
        seen.clear()
        assert deep.select_seasons('src', tmp_path, 2023, 2026) == [2025, 2026]
        assert seen == [2026, 2025, 2024]
        assert (tmp_path / 'games.2024.csv').exists()
    monkeypatch.setattr(deep, 'run', lambda y: (None, None, pd.DataFrame([dict(game_id=1, season_type=2, status='excluded', reason='缺表')]), None))
    assert deep.select_seasons('src', tmp_path, 2023, 2026) == []


def test_選季中斷令舊草稿失效(tmp_path, monkeypatch):
    monkeypatch.setattr(deep, 'tables', lambda src, y: (y,))
    def good(y):
        return None, None, pd.DataFrame([dict(game_id=1, season_type=2, status='ok', reason='')]), None
    monkeypatch.setattr(deep, 'run', good)
    assert deep.select_seasons('src', tmp_path, 2026, 2026) == [2026]
    assert (tmp_path / 'EXP-草稿.md').exists()
    def interrupted(y):
        raise OSError('中斷')
    monkeypatch.setattr(deep, 'run', interrupted)
    with pytest.raises(OSError):
        deep.select_seasons('src', tmp_path, 2026, 2026)
    assert not (tmp_path / 'EXP-草稿.md').exists()
    assert (tmp_path / 'select.未完成').exists()
    monkeypatch.setattr(deep, 'run', good)
    assert deep.select_seasons('src', tmp_path, 2026, 2026) == [2026]
    assert (tmp_path / 'EXP-草稿.md').exists()
    assert not (tmp_path / 'select.未完成').exists()


def test_選季共用鎖同寫表後中斷(tmp_path, monkeypatch):
    import threading
    started, entered = threading.Event(), threading.Event()
    monkeypatch.setattr(deep, 'tables', lambda src, y: (y,))
    def fail(y):
        entered.set()
        if y == 2025:
            raise OSError('讀取中斷')
        return None, None, pd.DataFrame([dict(game_id=1, season_type=2, status='ok', reason='')]), None
    monkeypatch.setattr(deep, 'run', fail)
    def select():
        started.set()
        with pytest.raises(OSError):
            deep.select_seasons('src', tmp_path, 2025, 2026)
    (tmp_path / 'EXP-草稿.md').write_text('舊草稿')
    with deep.locked(tmp_path, False):
        t = threading.Thread(target=select)
        t.start()
        assert started.wait(2) and not entered.wait(.1)
    t.join(2)
    assert not t.is_alive() and entered.is_set()
    assert (tmp_path / 'games.2026.csv').exists()
    assert (tmp_path / 'select.未完成').exists()
    assert not (tmp_path / 'EXP-草稿.md').exists()


@pytest.mark.parametrize('mode', ['超標', '寫入中斷', '正常'])
def test_手動重跑令選季草稿失效(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(deep, 'tables', lambda src, y: (y,))
    def good(y):
        return None, None, pd.DataFrame([dict(game_id=1, season_type=2, status='ok', reason='')]), pd.DataFrame()
    monkeypatch.setattr(deep, 'run', good)
    assert deep.select_seasons('src', tmp_path, 2026, 2026) == [2026]
    assert (tmp_path / 'EXP-草稿.md').exists()
    def rerun(y, **_):
        status = 'excluded' if mode == '超標' else 'ok'
        return None, None, pd.DataFrame([dict(game_id=1, season_type=2, status=status, reason='缺節' if status == 'excluded' else '')]), pd.DataFrame(columns=deep.SHOT)
    monkeypatch.setattr(deep, 'run', rerun)
    if mode == '寫入中斷':
        monkeypatch.setattr(pd.DataFrame, 'to_csv', lambda *a, **k: (_ for _ in ()).throw(OSError('寫入中斷')))
    if mode == '正常':
        monkeypatch.setattr(pd.DataFrame, 'to_parquet', lambda *a, **k: None)
        monkeypatch.setattr(deep, 'seal', lambda *a: None)
    monkeypatch.setattr(sys, 'argv', ['deep.py', 'src', str(tmp_path), str(deep.FIRST)])
    with pytest.raises((SystemExit, OSError)):
        with deep.locked(tmp_path, True):
            deep.main()
    assert not (tmp_path / 'EXP-草稿.md').exists()
    assert (tmp_path / 'select.未完成').exists()


def test_舊23欄agg同步ok場與籃板垃圾時間():
    reb = ev(4, 500, is_rebound=True, is_offensive_rebound=False, is_deadball_rebound=False, rebound_player_id=6, home_score=100, away_score=95)
    gt = ev(4, 300, is_garbage_time=True, home_score=120, away_score=80)
    ok_events = [shot(1, 700, 1, True, dist=1., family='layup', assist=2, is_transition=True),
                 shot(1, 650, 1, dist=26., family='jump_shot', text='misses 26-foot jumper'),
                 sub(1, 600, 1, 6), reb, gt]
    good = tables(1, ok_events, official={1: (2, 1, 1, 0)}, mins={1: 2., 6: 46.})
    bad = tables(2, [shot(1, 700, 1)])                                                  # 官方出手對唔上 -> excluded
    agg_out = []
    t, _, L, s = deep.run(*season_of(good, bad), agg_out=agg_out)
    assert dict(zip(L.game_id, L.status)) == {1: 'ok', 2: 'excluded'}
    ag = pd.DataFrame(agg_out)
    assert set(ag.game_id) == {1}                                                       # 被剔場唔入 agg
    by_p = ag.set_index('player_id')
    p1, p6 = by_p.loc[1], by_p.loc[6]
    assert p1.opp_team_id == A and p1.rim == 1 and p1.three == 1 and p1.mid == 0
    assert p1.trans == 1 and p1.asd == 1 and p6.dr == 1 and p6.dch == 1
    assert p1.stints == 1 and p1['first'] == 120 and p6.stints == 1
    assert (ag.tma[ag.player_id == 2] == 2).all() and (ag.tmm[ag.player_id == 2] == 1).all()
    assert (ag.g_sec == 2880).all() and (ag.g_ng == 2580).all() and (ag.g_cl == 420).all()
    assert p1.three == t.set_index('player_id').loc[1, 'three']


def test_basefeat_截止日同拒收非ok場():
    import basefeat
    rows = []
    for yr, start in ((2023, '2022-11-01'), (2024, '2023-11-01')):
        for i in range(6):
            day = str((pd.Timestamp(start) + pd.Timedelta(days=2 * i)).date())
            for t_id, o_id, pid in ((H, A, 1), (A, H, 11)):
                rows.append(dict(game_id=yr * 100 + i, date=day, player_id=pid, team_id=t_id, opp_team_id=o_id, yr=yr,
                                 min=1200., ng=1000., cl=120., q1=300., first=300., stints=2., dch=8., och=6., dr=4., or_=1.,
                                 tmm=6., tma=12., load=8., tload=40., rim=2., mid=2., three=2., fga=6., asd=2., made=3., trans=1., putb=0., ast=2.,
                                 g_sec=2880., g_ng=2400., g_cl=240.))
    a = pd.DataFrame(rows)
    target = a[a.yr == 2024][['game_id', 'date', 'player_id', 'team_id']].reset_index(drop=True)
    z, miss = basefeat.build(a, 2023, target)
    assert len(z) == len(target) and z.shape[1] == 23 and miss == 0
    day = sorted(target.date.unique())[3]
    now = target[target.date == day]
    cut, _ = basefeat.build(a, 2023, now, cut=day)
    pd.testing.assert_frame_equal(cut, z.loc[now.index], check_exact=True)
    with pytest.raises(ValueError, match='ok'):
        basefeat.build(a, 2023, target.iloc[:1].assign(game_id=999999))


def test_build_base_只讀ok場(tmp_path):
    import build_base, deep as dp
    for name in dp.files_for(2011):
        (tmp_path / name).write_text('x')
    pd.DataFrame([dict(game_id=10, status='ok'), dict(game_id=20, status='excluded')]).to_csv(tmp_path / 'games.2011.csv', index=False)
    dp.seal(tmp_path, 2011)
    assert build_base.load_ok_ids(tmp_path, 2011) == {10}


def test_verify_all_重寫草稿同清標記(tmp_path):
    for y in (2011, 2012):
        for name in deep.files_for(y):
            (tmp_path / name).write_text('x')
        pd.DataFrame([dict(game_id=y * 10 + 1, date=f'{y}-01-10', season_type=2, status='ok', reason='', detail='')]).to_csv(tmp_path / f'games.{y}.csv', index=False)
        deep.seal(tmp_path, y)
    (tmp_path / 'select.未完成').write_text('舊')
    assert deep.verify_all(tmp_path, 2011, 2012) == [2011, 2012]
    assert (tmp_path / 'EXP-草稿.md').exists() and not (tmp_path / 'select.未完成').exists()


def test_pack_d_超10MiB停機(tmp_path, monkeypatch):
    import pack_d
    small_table(tmp_path, (2023,))
    monkeypatch.setattr(pack_d, 'YEARS', (2023,))
    monkeypatch.setattr(pack_d, 'verify_features', lambda *a: None)
    monkeypatch.setattr(pack_d, 'CAP', 100)
    monkeypatch.setattr(pack_d, 'FILES', 20)
    monkeypatch.setattr(pack_d, 'season', lambda *a: ('game_id,date,y', '1,2023-01-01,' + 'x' * 10_485_761))
    with pytest.raises(SystemExit, match='10 MiB'):
        pack_d.pack(tmp_path, tmp_path / 'over', ['rot'], tmp_path)
    assert not (tmp_path / 'over').exists()
