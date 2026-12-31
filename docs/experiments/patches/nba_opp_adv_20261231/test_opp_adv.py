"""合成資料測試（系統 Python＋pytest；唔讀 parquet、唔用外置碟 venv）：
  PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider -rs docs/experiments/patches/nba_opp_adv_20261231/test_opp_adv.py -q
比率計法、唔睇今場、季初收縮、轉隊（連對手對位主力）、主客對調、正選分拆、美國日／悉尼留底日、得分核對（唔准無聲）、
真上載守門（colab_queue，冇後備）、判官（家族、季數）、功效代理、打包整合（連續季、K 欄、2027 日子、判官登記）、
訓練輸出接判官同盈利尺拆檔（xgboost 用替身；要 scipy）、盈利尺揀注口徑（要 scipy）、常數同 dev_inventory 一致。"""
import importlib.util
import io
import json
import runpy
import shutil
import sys
import types
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path[:0] = [str(HERE), str(REPO / '.agents/scripts')]
import build  # noqa: E402
import judge  # noqa: E402
import pack  # noqa: E402
import power  # noqa: E402
import profit_pair  # noqa: E402

POSN = ['PG', 'SG', 'SF', 'PF', 'C', 'G']
TMPL = dict(minutes=40., field_goals_attempted=10., field_goals_made=5., three_point_field_goals_attempted=4., three_point_field_goals_made=2.,
            free_throws_attempted=2., free_throws_made=1., offensive_rebounds=1., defensive_rebounds=4., assists=3., turnovers=2., steals=1.,
            blocks=1., fouls=2.)


def rows(gid, day, home, away, mod=None, roster=None, kind=2):
    """一場：每隊 6 人（頭 5 個正選），mod = {隊或者球員: {欄: 值}}（球員蓋過隊）。"""
    mod, roster, out = mod or {}, roster or {}, []
    for team, opp, ha in ((home, away, 'home'), (away, home, 'away')):
        for i, pid in enumerate(roster.get(team, [team * 100 + j for j in range(6)])):
            r = dict(TMPL)
            r.update(mod.get(team, {}))
            r.update(mod.get(pid, {}))
            starter = r.pop('starter', i < 5)
            r.setdefault('points', 2 * (r['field_goals_made'] - r['three_point_field_goals_made']) + 3 * r['three_point_field_goals_made'] + r['free_throws_made'])
            r['rebounds'] = r['offensive_rebounds'] + r['defensive_rebounds']
            out.append(dict(game_id=gid, season_type=kind, game_date=day, athlete_id=pid, team_id=team, opponent_team_id=opp, starter=starter,
                            home_away=ha, athlete_position_abbreviation=POSN[i % 6], **r))
    return out


def raw_of(games):
    return pd.DataFrame([r for g in games for r in rows(*g[:4], **(g[4] if len(g) > 4 else {}))])


def box(games, season):
    return build.clean(raw_of(games), season)


def schedule(n, start='2023-11-01', seed=0, gid0=1):
    """4 隊輪住打；每場每隊隨機改少少數，等比率唔會全部一樣。"""
    rng, out = np.random.default_rng(seed), []
    pairs = [((1, 2), (3, 4)), ((1, 3), (2, 4)), ((1, 4), (2, 3))]
    for k in range(n):
        day = str((pd.Timestamp(start) + pd.Timedelta(days=2 * k)).date())
        for j, (h, a) in enumerate(pairs[k % 3]):
            mod = {t: dict(offensive_rebounds=float(rng.integers(0, 3)), defensive_rebounds=float(rng.integers(3, 6)),
                           field_goals_made=float(rng.integers(3, 7)), assists=float(rng.integers(1, 5))) for t in (h, a)}
            out.append((gid0 + 10 * k + j, day, h, a, dict(mod=mod)))
    return out


def feats(games, year=2024, prev=None):
    b = box(games, year)
    if prev:
        b = pd.concat([box(prev, year - 1), b], ignore_index=True)
    return build.features(b, year)


@pytest.fixture
def exact(monkeypatch):
    """收縮、衰減全部閂咗：直接對手計。"""
    for k, v in dict(K_TEAM=0., K_PLAYER=0., K_PM=0., K_MIN=0., HALF=1e12).items():
        monkeypatch.setattr(build, k, v)


# ── 計法 ────────────────────────────────────────────────────────────────────
def test_比率計法(exact):
    g = [(1, '2023-11-01', 1, 2, dict(mod={2: dict(defensive_rebounds=3.)})), (2, '2023-11-03', 1, 3)]
    f = feats(g).set_index(['game_id', 'player_id'])
    r = f.loc[(2, 100)]
    assert r.z_rate_tm_orb == pytest.approx(6 / (6 + 18))                 # 本隊 OREB 6、對手 DREB 18
    assert r.z_rate_tm_drb == pytest.approx(24 / (24 + 6))
    assert r.z_rate_tm_efg == pytest.approx((30 + .5 * 12) / 60)
    assert r.z_rate_tm_ast == pytest.approx(18 / 30)
    P = 60 + .44 * 12 + 12 - 6                                              # 兩隊回合一樣
    assert r.z_rate_tm_tov == pytest.approx(12 / P)
    assert r.z_rate_tm_miss == pytest.approx((60 - 30 + .44 * (12 - 6)) / P)
    assert r.z_opp_tr_orb == pytest.approx(12 / 54)                         # 對手（3 隊）冇比賽 → 當季聯盟（兩隊場合計）
    fr = 40 / 48                                                            # 上場時間 ÷（球隊分鐘 ÷ 5）
    assert r.z_usage_adv == pytest.approx((10 + .44 * 2 + 2) / (fr * (60 + .44 * 12 + 12)))
    assert r.z_rate_adv_ts == pytest.approx(13 / (2 * (10 + .44 * 2)))
    assert r.z_rate_adv_drb == pytest.approx(4 / (fr * (24 + 6)))
    assert r.z_rate_adv_orb == pytest.approx(1 / (fr * (6 + 18)))
    assert r.z_rate_adv_ast == pytest.approx(3 / (fr * 30 - 5))
    assert build.log5(.3, .5, .5) == pytest.approx(.3) and build.log5(.5, .5, .5) == pytest.approx(.5)
    mx = r.z_opp_mx_orb
    assert mx == pytest.approx(build.log5(.25, 1 - r.z_opp_tr_drb, 12 / 54))


def test_唔睇今場():
    g = schedule(9)
    day = g[15][1]
    a = feats(g)
    rng = np.random.default_rng(5)
    bad = []
    for gid, d, h, aw, kw in g:
        if d == day:                                                        # 今場所有數亂改，連正選都反轉
            mod = {p: dict(minutes=float(rng.integers(5, 45)), points=float(rng.integers(0, 40)), offensive_rebounds=float(rng.integers(0, 6)),
                           defensive_rebounds=float(rng.integers(0, 12)), assists=float(rng.integers(0, 12)), field_goals_made=float(rng.integers(0, 9)),
                           steals=float(rng.integers(0, 4)), starter=bool(rng.integers(0, 2)))
                   for t in (h, aw) for p in range(t * 100, t * 100 + 6)}
            kw = dict(mod=mod)
        bad.append((gid, d, h, aw, kw))
    b = feats(bad)
    pre = [c for c in build.ALL_COLS if c not in build.K_COLS]
    x, y = a[a.date == day], b[b.date == day]
    assert len(x) == 24
    pd.testing.assert_frame_equal(x[build.KEYS + pre].reset_index(drop=True), y[build.KEYS + pre].reset_index(drop=True))
    later = a.date > day
    assert not np.allclose(a.loc[later, pre].to_numpy(float), b.loc[later, pre].to_numpy(float))   # 之後嘅日子先會變
    assert not np.allclose(x[build.K_COLS].to_numpy(float), y[build.K_COLS].to_numpy(float))      # 已知正選組（只報）先睇今場


def test_季初收縮():
    prev = schedule(12, start='2022-11-01', seed=1, gid0=1000)
    g = [(1, '2023-11-01', 1, 2, dict(mod={1: dict(offensive_rebounds=3.)})), (2, '2023-11-03', 1, 3)]
    f = feats(g, prev=prev).set_index(['game_id', 'player_id'])
    p23 = box(prev, 2023)
    t = p23.groupby(['game_id', 'team_id'])[['OREB', 'DREB']].sum().reset_index()
    o = t.merge(t, on='game_id', suffixes=('', '_op'))
    o = o[o.team_id != o.team_id_op]
    lg = o.OREB.sum() / (o.OREB + o.DREB_op).sum()
    assert f.loc[(1, 100)].z_rate_tm_orb == pytest.approx(lg)              # 開季第一場 = 上季聯盟
    raw = 18 / (18 + 24)
    pd_ = (o.OREB + o.DREB_op).sum() / len(o)
    want = (18 + build.K_TEAM * pd_ * lg) / (24 + 18 + build.K_TEAM * pd_)
    v = f.loc[(2, 100)].z_rate_tm_orb
    assert v == pytest.approx(want) and abs(v - lg) < abs(raw - lg)        # 打咗一場：大部分仲係先驗
    assert f.loc[(1, 100)].z_opp_dv_none == 1.                             # 名單按季：開季第一場未知對手對位主力
    assert f.loc[(2, 300)].z_minutes_sb_nst == 0.                          # 新季未有場：當季正選數 0（上季照入往績）


def test_轉隊():
    """正式收縮參數（唔用 exact：收縮 0 時第一日可以有球隊進攻籃板 0）。
    105（1 隊 G，48 分鐘）第 5 個比賽日起轉去 2 隊；1 隊另外兩個 G（100、101）只打 15 分鐘。"""
    g = schedule(6)
    moved = []
    for k, (gid, d, h, a, kw) in enumerate(g):
        mod = {**kw['mod'], 100: dict(minutes=15.), 101: dict(minutes=15.), 105: dict(minutes=48.)}
        kw = dict(mod=mod)
        if k >= 8:
            ro = {1: [100, 101, 102, 103, 104], 2: [200, 201, 202, 203, 204, 205, 105]}
            kw = dict(kw, roster={t: ro[t] for t in (h, a) if t in ro})
        moved.append((gid, d, h, a, kw))
    f = feats(moved)
    last = f[f.date == f.date.max()]
    me = last[last.player_id == 105].iloc[0]
    mates = last[last.team_id == 2]
    tm = [c for c in build.O_COLS if c.startswith(('z_rate_tm_', 'z_opp_tr_'))]
    assert me.team_id == 2
    assert (mates[tm].to_numpy(float) == me[tm].to_numpy(float)).all()     # 球隊同對手欄跟新隊
    old = last[last.team_id == 1]
    assert len(old) and not np.allclose(old[tm].iloc[0].to_numpy(float), me[tm].to_numpy(float))
    hist = f[(f.player_id == 105)]
    assert len(hist) == 6 and hist.z_minutes_sb_nbn.iloc[-1] == 5          # 本人往績跨隊照計（全部後備）
    assert set(hist.team_id) == {1, 2}
    # 最尾一日 4 隊對 1 隊：1 隊 G 對位主力唔可以係已轉走嘅 105（近 5 場平均 38.4 分鐘），要係 100（15 分鐘）
    g4 = last[(last.team_id == 4) & last.player_id.isin([400, 401, 405])]
    assert len(g4) == 3
    assert np.allclose(g4.z_opp_dv_min, 15.) and (g4.z_opp_dv_none == 0.).all()
    assert (g4.z_opp_dv_outmin == 0.).all() and (g4.z_opp_dv_out == 0.).all()   # 轉走唔當缺陣


def test_主客對調():
    g = schedule(7)
    a = feats(g)
    raw = raw_of(g)
    raw['home_away'] = raw.home_away.map({'home': 'away', 'away': 'home'})
    b = build.features(build.clean(raw, 2024), 2024)
    pd.testing.assert_frame_equal(a, b)                                     # 主客調轉，一格都唔變
    day = a[a.date == a.date.max()]
    gid = day.game_id.iloc[0]
    one = day[day.game_id == gid]
    A, B = sorted(one.team_id.unique())
    ra, rb = one[one.team_id == A].iloc[0], one[one.team_id == B].iloc[0]
    assert ra.z_opp_tr_orb == pytest.approx(rb.z_rate_tm_orb) and rb.z_opp_tr_drb == pytest.approx(ra.z_rate_tm_drb)
    assert ra.z_opp_mx_drb == pytest.approx(1 - rb.z_opp_mx_orb)            # 我防守籃板 = 1 − 佢進攻籃板（同一條式）
    assert ra.z_opp_mx_oppch == pytest.approx(rb.z_opp_mx_ownch)


def test_正選分拆(exact):
    seq = [True, False, True, False, False]
    g = []
    for k, st in enumerate(seq + [True]):
        m = dict(minutes=40., points=20.) if st else dict(minutes=20., points=5.)
        g.append((k + 1, f'2023-11-{2 * k + 1:02d}', 1, 2, dict(mod={105: dict(m, starter=st)})))
    f = feats(g)
    r = f[(f.player_id == 105) & (f.game_id == 6)].iloc[0]
    assert r.z_rate_sb_st_pts == pytest.approx(.5) and r.z_rate_sb_bn_pts == pytest.approx(.25)
    assert r.z_minutes_sb_st == pytest.approx(40) and r.z_minutes_sb_bn == pytest.approx(20)
    assert (r.z_minutes_sb_nst, r.z_minutes_sb_nbn) == (2., 3.)
    w = [.5 ** (i / build.HALF_START) for i in range(5)]
    p = (sum(a * s for a, s in zip(w, [0, 0, 1, 0, 1])) + .5) / (sum(w) + 1)   # 新 → 舊
    assert r.z_minutes_sb_p == pytest.approx(p)
    assert r.z_minutes_sb_exp == pytest.approx(p * 40 + (1 - p) * 20)
    assert r.z_rate_sb_exp_pts == pytest.approx(p * 20 + (1 - p) * 5)
    assert r.z_minutes_sbknown == 1. and r.z_rate_sbk_exp_pts == pytest.approx(20)
    g[-1] = (6, g[-1][1], 1, 2, dict(mod={105: dict(minutes=20., points=5., starter=False)}))
    r2 = feats(g)
    r2 = r2[(r2.player_id == 105) & (r2.game_id == 6)].iloc[0]
    assert r2.z_minutes_sbknown == 0. and r2.z_rate_sbk_exp_pts == pytest.approx(5)
    assert all(r2[c] == r[c] for c in build.B_COLS)                         # 賽前估唔受今場正選影響


# ── 日子同資料界線 ──────────────────────────────────────────────────────────
DAYS27 = ['2026-10-27', '2026-10-28', '2026-10-29', '2026-10-30', '2026-10-31', '2026-11-05', '2026-11-29', '2026-11-30', '2026-12-02']
KEPT27 = ['2026-10-27', '2026-10-30', '2026-11-05', '2026-11-29']


def test_美國日同悉尼留底日():
    g = [(i + 1, d, 1, 2) for i, d in enumerate(DAYS27)]
    assert sorted(box(g, 2027).date.unique()) == KEPT27                     # 10-28→悉尼 10-29、10-31→11-01、11-30→12-01 都剷
    build.check_repo()                                                      # 留底日、截止日同 dev_inventory 一樣
    import dev_inventory
    hold, cutoff = set(dev_inventory.NBA_HOLDOUT_DAYS), dev_inventory.CUTOFF
    ok = lambda x: x < cutoff and x.isoformat() not in hold  # noqa: E731   measure.py eligible（2026-27 段）
    d = date(2026, 10, 1)
    while d <= date(2026, 12, 10):
        want = ok(d) and ok(d + timedelta(days=1))                         # measure.py us_day_ok
        assert build.us_day_ok(d.isoformat()) == want == profit_pair.us_ok(d.isoformat()), d
        d += timedelta(days=1)
    assert profit_pair.HOLDOUT == hold == set(build.HOLDOUT)


def test_得分對唔到唔入歷史():
    g = schedule(3)
    raw = raw_of(g)
    team = raw.groupby(['game_id', 'team_id']).points.sum().rename('team_score').reset_index()
    team.loc[0, 'team_score'] += 1
    b = build.clean(raw, 2024, team)
    assert b[b.game_id == team.game_id[0]].bad.all() and not b[b.game_id != team.game_id[0]].bad.any()
    team.team_score += 5
    with pytest.raises(ValueError):
        build.clean(raw, 2024, team)


def test_得分核對唔准無聲():
    store = {}
    for y, start in ((2023, '2022-11-01'), (2024, '2023-11-01')):
        raw = raw_of(schedule(3, start=start, gid0=(y - 2000) * 1000))
        store[f'player_box_{y}.parquet'] = raw
        store[f'team_box_{y}.parquet'] = raw.groupby(['game_id', 'team_id']).points.sum().rename('team_score').reset_index()

    def reader(s):
        def read(path):
            if Path(path).name not in s:
                raise FileNotFoundError(path)
            return s[Path(path).name]
        return read
    b, checks = build.load('p', 't', 2024, read=reader(store))
    assert [(c['season'], c['games'], c['checked'], c['bad']) for c in checks] == [(2023, 6, 6, 0), (2024, 6, 6, 0)]
    with pytest.raises(ValueError):
        build.load('p', '', 2024, read=reader(store))                       # 冇 --team
    with pytest.raises(FileNotFoundError):
        build.load('p', 't', 2024, read=reader({k: v for k, v in store.items() if k != 'team_box_2024.parquet'}))
    with pytest.raises(ValueError):
        build.load('p', 't', 2024, read=reader(dict(store, **{'team_box_2024.parquet': store['team_box_2024.parquet'].drop(columns='team_score')})))


def test_欄名守門():
    import colab_queue                                                      # 真守門；import 唔到就係測試失敗，唔用抄本
    identity, allowed = colab_queue.DOMAIN_COLUMNS['nba']
    import re
    for c in build.KEYS + build.ALL_COLS:
        assert re.fullmatch(allowed, c), c
        assert not colab_queue.PRICE_PARTS.search(c) and not colab_queue.PRICE_TOKENS.intersection(c.split('_')) and 'line' not in c.split('_'), c
    assert not any(c.startswith(('z_opp_f_', 'z_opp_l5_', 'z_opp_pos_', 'z_opp_pb_')) for c in build.ALL_COLS)   # 唔撞新底／逐球舊欄


# ── 判官同功效 ──────────────────────────────────────────────────────────────
def test_判官三分():
    assert judge.holm([.01, .04]) == [.02, .04]
    assert judge.FAMILY == pack.FAMILY == power.FAMILY
    adj = judge.family_p({'all': .004, 'B': .03})                            # 冇開嘅 O／D／A 當 p = 1，家族照舊 5
    assert adj['all'] == pytest.approx(.02) and adj['B'] == pytest.approx(.12) and adj['O'] == 1.
    ok = (-1e-4, -2e-4, -0.5e-4, .001)
    S = {y: (-1e-4, 0, 0) for y in range(2023, 2027)}
    K = {s: (-1e-4, -2e-4, 1e-5) for s in judge.STATS}
    assert judge.verdict_of(ok, S, K, .01, 4) == '過關'
    assert judge.verdict_of(ok, {**S, 2023: (1e-4, 0, 0)}, K, .01, 4) == '過關'            # 4 季 3 季改善
    assert judge.verdict_of(ok, {**S, 2023: (1e-4, 0, 0), 2024: (1e-4, 0, 0)}, K, .01, 4) == '分唔到'
    assert judge.verdict_of((2e-4, 1e-4, 3e-4, .99), S, K, .99, 4) == '明顯變差'
    assert judge.verdict_of((-1e-5, -5e-5, 3e-5, .3), S, K, .5, 4) == '分唔到'
    K2 = dict(K, REB=(3e-4, 1e-4, 5e-4))
    assert judge.verdict_of(ok, S, K2, .01, 4) == '分唔到'                  # 有一項明顯變差就唔過


def test_功效_holm():
    se = [1e-4] * 5
    assert min(power.holm_power([-1e-3] * 5, se, sims=20000)) > .99
    assert max(power.holm_power([0.] * 5, se, sims=20000)) < .03
    one = power.holm_power([-3e-4, 0, 0, 0, 0], se, sims=20000)             # 單臂 μ = 3：第一步要 z > 2.33
    assert .7 < one[0] < .8 and max(one[1:]) < .02
    assert power.holm_power([5e-4] * 5, se, sims=20000) == [0.] * 5         # 變差方向唔計功效


def power_data(seed=3, n=300):
    rng = np.random.default_rng(seed)
    pred, adv, gid = [], [], 0
    for season in range(2022, 2027):
        for i in range(n):
            gid += 1
            day = str((pd.Timestamp(f'{season - 1}-11-01') + pd.Timedelta(days=int(i % 60))).date())
            x = rng.standard_normal(len(power.GROUPS['all']))
            adv.append(dict(game_id=gid, player_id=7, date_adv=day, season_adv=season, **dict(zip(power.GROUPS['all'], x))))
            signal = 1.5 * x[power.GROUPS['all'].index('z_minutes_sb_p')]
            for s in power.STATS:
                c = np.array([1., 0., -1.])
                p_true, p_mod = 1 / (1 + np.exp(-(c + signal))), 1 / (1 + np.exp(-c))
                u = rng.random()
                y = 15 if u < p_true[2] else 10 if u < p_true[1] else 5 if u < p_true[0] else 0
                pred.append(dict(game_id=gid, player_id=7, date=day, season=season, stat=s, y=y, l0=5, l1=10, l2=15,
                                 p0_avg=p_mod[0], p1_avg=p_mod[1], p2_avg=p_mod[2]))
    return pd.DataFrame(pred), pd.DataFrame(adv)


def test_功效代理():
    pred, adv = power_data()
    r = power.run(pred, adv, 2021)
    assert r['tests'] == [2023, 2024, 2025, 2026] and r['rows'] == 4 * 300 * 4 and r['rows_all'] == len(pred)
    assert r['arms']['B']['delta'] < 0 and r['arms']['all']['delta'] < 0
    assert r['arms']['B']['power'] > .9 and r['arms']['O']['power'] < .5 and r['arms']['D']['power'] < .5
    assert 'B' in r['open'] and 'O' not in r['open']
    with pytest.raises(SystemExit):                                         # 一行接唔到 → 停
        power.run(pred, adv.iloc[1:], 2021)
    with pytest.raises(SystemExit):                                         # 日子對唔上 → 停
        power.run(pred, adv.assign(date_adv='2000-01-01'), 2021)


# ── 打包、訓練、判官、盈利尺整合 ──────────────────────────────────────────────
BASE_COLS = ([f'z_rate_s_{s}' for s in ('pts', 'reb', 'ast', 'fg3m')] + [f'z_rate_k_{s}' for s in ('pts', 'reb', 'ast', 'fg3m')]
             + ['z_minutes_s', 'z_minutes_start1'] + [f'z_rest_f{i:03d}' for i in range(92)])
MINS = [3, 8, 12, 16, 20, 23, 26, 29, 32, 35, 38, 42]                   # 每個上場時間格都有


def base_of(keys, seed):
    rng = np.random.default_rng(seed)
    b = keys[['game_id', 'date', 'player_id', 'team_id']].reset_index(drop=True).copy()
    n = len(b)
    for c in BASE_COLS:
        b[c] = rng.random(n) + .5
    for s, v in zip(('pts', 'reb', 'ast', 'fg3m'), (12., 5., 3., 1.5)):
        b[f'z_rate_s_{s}'] = v * (.6 + .8 * rng.random(n))
        b[f'z_rate_k_{s}'] = 4. + rng.random(n)
    b['z_minutes_s'] = 28. + 4 * rng.random(n)
    b['z_minutes_start1'] = (rng.random(n) < .5).astype(float)
    return b


def make_tables(root, first=2021, opened=('all', 'B', 'O', 'D', 'A')):
    base, adv = root / 'base', root / 'adv'
    base.mkdir()
    adv.mkdir()
    rng = np.random.default_rng(0)
    for y in range(first, 2027):
        a = build.features(box(schedule(3, start=f'{y - 1}-11-01', seed=y, gid0=(y - 2000) * 1000), y), y)
        a.to_csv(adv / f'adv.{y}.csv', index=False, float_format='%.5g')
        base_of(a, y).to_csv(base / f'feat.{y}.csv', index=False)
        lab = []
        for i, (g, p) in enumerate(zip(a.game_id, a.player_id)):
            for s in pack.LAB:
                lab.append(dict(game_id=g, player_id=p, stat=s, y=MINS[i % 12] if s == 'MIN' else int(rng.integers(0, 25))))
        pd.DataFrame(lab).to_csv(base / f'label.{y}.csv', index=False)
    games27 = [g for i, d in enumerate(DAYS27) for g in ((90000 + 2 * i, d, 1, 2), (90001 + 2 * i, d, 3, 4))]
    raw27 = raw_of(games27)
    a27 = build.features(build.clean(raw27, 2027), 2027)
    a27.to_csv(adv / 'adv.2027.csv', index=False, float_format='%.5g')
    keys27 = raw27.rename(columns={'athlete_id': 'player_id'}).assign(date=raw27.game_date)
    base_of(keys27, 27).to_csv(root / 'feat.2027.csv', index=False)             # 新底 2027 表有齊所有日（pack 要自己剷）
    tests = list(range(first + 2, 2027))
    pw = dict(family=list(pack.FAMILY), first=first, tests=tests, open=[a for a in pack.FAMILY if a in opened],
              arms={a: dict(power=.9 if a in opened else .1) for a in pack.FAMILY})
    (root / 'power.json').write_text(json.dumps(pw), encoding='utf-8')
    return ['--base', str(base), '--adv', str(adv), '--base27', str(root / 'feat.2027.csv'), '--adv27', str(adv / 'adv.2027.csv'),
            '--power', str(root / 'power.json'), '--first', str(first)]


def header(path):
    import gzip
    with gzip.open(path, 'rt') as f:
        return f.readline().strip().split(',')


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def packed(tmp_path_factory):
    root = tmp_path_factory.mktemp('pack')
    args = make_tables(root)
    with redirect_stdout(io.StringIO()):
        pack.main(args + ['--out', str(root / 'out')])
    return root, args


def test_打包整合(packed):
    import colab_queue
    root, args = packed
    out = root / 'out'
    meta = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
    assert meta['seasons'] == list(range(2021, 2027)) and meta['tests'] == [2023, 2024, 2025, 2026]
    assert meta['days27'] == KEPT27                                         # 美國日／翌日悉尼留底日、截止後全部剷
    jm = load_module(out / 'judge.py', 'judge_packed')
    assert jm.JOB_ARMS == {'j1': ('all', 'B', 'O', 'D'), 'j2': ('A', 'no_O', 'no_D', 'no_B'), 'j3': ('no_A', 'known')}
    assert jm.KNOWN_JOB == 'j3' and jm.TESTS == [2023, 2024, 2025, 2026] and sorted(jm.ROWS) == jm.TESTS and jm.OPEN == pack.FAMILY
    for job in ('j1', 'j2', 'j3', 'final'):
        spec = json.loads((out / f'{job}.json').read_text(encoding='utf-8'))
        files = (out / f'inputs_{job}.txt').read_text(encoding='utf-8').split('\n')[:-1]
        assert files == spec['input'] and len(files) <= 20
        heads = [header(p) for p in files]
        has_k = any(c in h for h in heads for c in build.K_COLS)
        assert has_k == (job == 'j3'), job                                  # K 欄淨係 known 單有；final（連 2027）冇
        colab_queue.apply_domain(colab_queue.with_defaults(spec))           # 真上載守門（欄名、日子、留底日、截止日）
        s = (out / f'{job}.py').read_text(encoding='utf-8')
        assert f'JOB = {job!r}' in s and 'KNOWN = ' + str(job == 'j3') in s
    assert any('nba27.' in p for p in json.loads((out / 'final.json').read_text())['input'])
    cmds = (out / 'commands.txt').read_text(encoding='utf-8').splitlines()
    assert cmds[0].startswith('python3 .agents/scripts/colab_followup.py register --id nba-oppadv-j3-20261231 ')
    assert "--arg '{result:nba-oppadv-j1-20261231}' --arg '{result:nba-oppadv-j2-20261231}' --arg '{result}'" in cmds[0]
    assert [c.split('--id ')[-1] for c in cmds[1:]] == [f'nba-oppadv-{j}-20261231' for j in ('j1', 'j2', 'j3', 'final')]
    assert (out / 'final_arms.txt').read_text().split() == ['base', *pack.FAMILY]


def test_打包唔准漏季(tmp_path):
    args = make_tables(tmp_path)
    (tmp_path / 'adv' / 'adv.2023.csv').unlink()                            # 中間季唔見咗
    with pytest.raises(SystemExit, match='訓練季唔齊'):
        pack.main(args + ['--out', str(tmp_path / 'out')])
    assert not (tmp_path / 'out').exists()


def test_打包按功效開臂(tmp_path):
    args = make_tables(tmp_path, opened=('B',))
    with redirect_stdout(io.StringIO()):
        pack.main(args + ['--out', str(tmp_path / 'out')])
    jm = load_module(tmp_path / 'out' / 'judge.py', 'judge_b')
    assert jm.JOB_ARMS == {'j1': ('B',)} and jm.KNOWN_JOB is None and jm.OPEN == ('B',)   # all 冇開：唔跑逐組拿走同 known
    none = tmp_path / 'none'
    none.mkdir()
    args = make_tables(none, opened=())
    with pytest.raises(SystemExit, match='功效全部'):
        pack.main(args + ['--out', str(none / 'out')])


def stub_xgboost():
    """xgboost 替身：只測管道（欄、形狀、輸出格式），唔測模型。"""
    xgb = types.ModuleType('xgboost')

    class DMatrix:
        def __init__(self, data, label=None, base_margin=None):
            self.n, self.margin = len(data), None if base_margin is None else np.asarray(base_margin, float)

    class Booster:
        def __init__(self, params, rounds):
            self.params, self.best_iteration = params, rounds - 1

        def __getitem__(self, s):
            return self

        def predict(self, dm):
            if self.params.get('objective') == 'multi:softprob':
                return np.full((dm.n, self.params['num_class']), 1 / self.params['num_class'], dtype=np.float32)
            return np.exp(np.zeros(dm.n) if dm.margin is None else dm.margin)

        def get_score(self, importance_type='gain'):
            return {}
    xgb.DMatrix, xgb.Booster = DMatrix, Booster
    xgb.train = lambda params, dtrain, rounds, evals=(), early_stopping_rounds=None, verbose_eval=None: Booster(params, rounds)
    return xgb


def test_訓練輸出接判官同盈利尺(packed, tmp_path, monkeypatch):
    pytest.importorskip('scipy', reason='train.py 要 scipy；冇就靠指令第 4 步 venv SMOKE')
    root, _ = packed
    out = root / 'out'
    monkeypatch.setitem(sys.modules, 'xgboost', stub_xgboost())
    monkeypatch.setenv('SMOKE', '1')
    monkeypatch.setenv('XDEV', 'cpu')
    preds = []
    for job in ('j1', 'j2', 'j3', 'final'):
        d = tmp_path / job
        d.mkdir()
        for p in (out / f'inputs_{job}.txt').read_text(encoding='utf-8').split('\n')[:-1]:
            shutil.copy(p, d)
        monkeypatch.setenv('NBA_ROOT', str(d))
        with redirect_stdout(io.StringIO()):
            runpy.run_path(str(out / f'{job}.py'), run_name='__main__')
        if job != 'final':
            preds.append(str(d / 'pred.csv.gz'))
    jm = load_module(out / 'judge.py', 'judge_smoke')
    buf = io.StringIO()
    with redirect_stdout(buf):
        jm.main(['--smoke', *preds])
    text = buf.getvalue()
    assert text.rstrip().endswith('試行，唔判') and '主判 all − base' in text and '正選轉換' in text
    profit_pair.split_npz(tmp_path / 'final' / 'pred27.npz', tmp_path / 'p27')
    z = np.load(tmp_path / 'p27' / 'pred27_B.npz')
    assert sorted(z.files) == sorted(['date', 'player_id', 'game_id', *profit_pair.STATS])
    assert sorted(set(map(str, z['date']))) == KEPT27
    assert sorted(p.stem for p in (tmp_path / 'p27').glob('*.npz')) == sorted(f'pred27_{a}' for a in ('base', *pack.FAMILY))


def test_盈利尺揀注用混合機率():
    pytest.importorskip('scipy', reason='profit_pair 向前擬合要 scipy')
    rng = np.random.default_rng(1)
    days = [str(date(2026, 10, 21) + timedelta(days=i)) for i in range(41)]
    rows_ = []
    for d in days:
        for i in range(30):
            q = rng.uniform(.3, .7)
            rows_.append(dict(date=d, game=f'g{i // 6}', player=i, stat='PTS', line=10.5, over=round(.95 / q, 2), under=round(.95 / (1 - q), 2),
                              y=int(rng.random() < q)))
    lines = pd.DataFrame(rows_)
    frames = {'base': lines.assign(m=.95 / lines.over / (.95 / lines.over + .95 / lines.under)),
              'B': lines.assign(m=np.where(rng.random(len(lines)) < .5, .95, .05))}   # 原始 m 亂嚟：EV 用 m 會落好多注
    with redirect_stdout(io.StringIO()):
        P, out = profit_pair.compare(frames)
    kept = frames['base']
    assert not set(kept.date) & {'2026-10-29', '2026-10-30', '2026-11-01', '2026-11-02', '2026-11-03', '2026-11-04'}
    k = (kept.date >= sorted(set(kept.date))[profit_pair.WARM]).to_numpy()
    t = kept.loc[k, profit_pair.SAME].reset_index(drop=True)
    want = profit_pair.bets(t, P['B'][k])
    pd.testing.assert_frame_equal(out['B'][want.columns], want)               # 揀注 = 混合機率
    assert len(profit_pair.bets(t, frames['B'].m.to_numpy()[k])) > 2 * max(len(out['B']), 1)
