"""EXP-20261231-01 合成資料測試：份額、時點、轉隊、背靠背、缺陣場數、分拆收縮、手風、欄名守門；
第二版：六格機率、模擬名單可重現、返嚟隊友變化項、F/C 合組、真名單同模擬名單同一條砌欄程式、Holm 家族固定、殘缺資料即停。
只用標準庫＋pytest（系統 Python 3.9 行得）。"""
import ast
import csv
import gzip
import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as B  # noqa: E402
import judge as J  # noqa: E402
import power as P  # noqa: E402

STAT0 = dict(MIN=0., PTS=0., REB=0., OREB=0., DREB=0., AST=0., FG3M=0., FG3A=0., FGA=0., FTA=0., TOV=0., LOAD=0.)


def row(day, gid, team, pid, pos='F', season=2025, **st):
    r = dict(STAT0, date=day, game_id=gid, team_id=team, athlete_id=pid, pos=pos, season=season)
    r.update({k: float(v) for k, v in st.items()})
    return r


def day_name(i):
    return f'2025-01-{i + 1:02d}'


def team_game(i, team, players, gid=None, **extra):
    """players: {pid: dict(stats, pos=…)}；冇喺 dict 入面 = 冇上陣。"""
    out = []
    for pid, st in players.items():
        st = dict(st)
        pos = st.pop('pos', 'F')
        out.append(row(day_name(i), gid or 1000 + i, team, pid, pos, **st, **extra))
    return out


BIG = dict(MIN=25, REB=8, OREB=3, DREB=5, PTS=10, AST=1, FG3A=0, LOAD=8, pos='C')       # 內線主力（似 Jalen Smith）
STAR = dict(MIN=30, REB=6, OREB=2, DREB=4, PTS=12, AST=2, FG3A=1, LOAD=10, pos='C')     # 本人（似 Claxton）
ROLE = dict(MIN=20, REB=2, OREB=0, DREB=2, PTS=8, AST=3, FG3A=4, LOAD=7, pos='G')


def season(n_games, absent_from=None, absent_pid=2, team=10, extra_rows=None):
    """一隊 n 場：1＝本人、2＝內線主力、3–6＝角色。absent_from 起 2 號冇上陣。"""
    days = []
    for i in range(n_games):
        players = {1: STAR, 2: BIG, 3: ROLE, 4: ROLE, 5: ROLE, 6: ROLE}
        if absent_from is not None and i >= absent_from:
            players = {k: v for k, v in players.items() if k != absent_pid}
        rows = team_game(i, team, players)
        rows += team_game(i, 99, {50 + j: ROLE for j in range(5)}, gid=1000 + i)      # 對手
        if extra_rows and i in extra_rows:
            rows += extra_rows[i]
        days.append((day_name(i), rows))
    return days


def feats(days, pid=1, game=None):
    out = B.run(days, 2025)
    got = [r for r in out if r['player_id'] == pid]
    return got if game is None else got[game]


def test_share_counts_only_absent_regular():
    days = season(12, absent_from=10)
    f = feats(days, game=10)                   # 10 號場：2 號喺 9 號場仲有打 → 保守版未當缺陣
    assert f['z_minutes_vacn'] == 0 and f['z_usage_vac_reb'] == 0
    assert f['z_minutes_vacubn'] == 1          # 上限版（今場名單）已經知
    f = feats(days, game=11)                   # 11 號場：上一場（10 號）冇打 → 保守版當缺陣
    team_reb = 6 + 8 + 2 * 4                   # 最近 10 場（1–10 號場）平均球隊籃板：九場 22、一場 14
    team_avg = (9 * 22 + 14) / 10
    assert f['z_usage_vac_reb'] == pytest.approx(8 / team_avg)
    assert f['z_usage_vac_oreb'] == pytest.approx(3 / ((9 * 5 + 2) / 10))
    assert f['z_usage_vacpos_reb'] == pytest.approx(8 / team_avg)      # 同位置（C）
    assert f['z_minutes_vacn'] == 1 and f['z_minutes_vac12'] == pytest.approx(25)
    assert team_reb == 22
    g = feats(days, pid=3, game=11)
    assert g['z_usage_vac_reb'] == pytest.approx(8 / team_avg) and g['z_usage_vacpos_reb'] == 0     # 後衛：唔同位置


def test_regular_threshold_and_min_apps():
    low = dict(BIG, MIN=11.9)
    days = []
    for i in range(12):
        players = {1: STAR, 2: low, 3: ROLE}
        if i >= 10:
            players.pop(2)
        days.append((day_name(i), team_game(i, 10, players) + team_game(i, 99, {50: ROLE, 51: ROLE}, gid=1000 + i)))
    assert feats(days, game=11)['z_minutes_vacn'] == 0           # 平均 11.9 分鐘唔算主力
    days = season(4, absent_from=2)
    assert feats(days, game=3)['z_minutes_vacn'] == 0            # 之前只打過 2 場（<3）唔算主力


def test_point_in_time_ignores_today_and_future():
    base = season(14, absent_from=10)
    f0 = feats(base, game=11)
    changed = []
    for d, rows in base:
        if d >= day_name(11):
            rows = [dict(r, REB=r['REB'] * 7 + 3, MIN=r['MIN'] + 9) for r in rows if not (r['athlete_id'] == 3 and d > day_name(11))]
        changed.append((d, rows))
    f1 = feats(changed, game=11)
    assert f0 == f1                            # 今場同之後嘅數據點改都唔郁（名單冇改）
    removed = [(d, [r for r in rows if not (d == day_name(11) and r['athlete_id'] == 4)]) for d, rows in base]
    f2 = feats(removed, game=11)
    cons = [c for c in B.ALL_COLS if c not in B.UB_COLS and c not in B.L_COLS]
    assert {c: f0[c] for c in cons} == {c: f2[c] for c in cons}  # 今場名單變 → 只有上限版同模擬名單（L）郁
    assert f2['z_minutes_vacubn'] == f0['z_minutes_vacubn'] + 1


def test_add_day_order_enforced():
    b = B.Builder()
    b.add_day([row('2025-01-02', 1, 10, 1, MIN=20)])
    with pytest.raises(ValueError):
        b.add_day([row('2025-01-02', 2, 10, 1, MIN=20)])
    with pytest.raises(ValueError):
        b.add_day([row('2025-01-01', 3, 10, 1, MIN=20)])


def test_transfer_not_counted_as_absent():
    other = {9: [row(day_name(9), 2009, 20, 2, 'C', **{k: v for k, v in BIG.items() if k != 'pos'}),
                 row(day_name(9), 2009, 21, 70, **{k: v for k, v in ROLE.items() if k != 'pos'})]}
    days = season(11, absent_from=9, extra_rows=other)        # 9 號日 2 號幫 20 隊打 → 轉會
    f = feats(days, game=10)
    assert f['z_minutes_vacn'] == 0 and f['z_minutes_vacubn'] == 0


def test_back_to_back_uses_yesterday():
    # season() 嘅日子係連續日 = 每場都係背靠背：昨日 10 號場冇打，今日 11 號場已經當缺陣
    days = season(12, absent_from=10)
    assert days[11][0] == '2025-01-12' and days[10][0] == '2025-01-11'
    assert feats(days, game=11)['z_minutes_vacn'] == 1
    assert feats(days, game=10)['z_minutes_vacn'] == 0        # 今日先缺陣，保守版唔知
    # 背靠背第二場復出：昨日休息、今日返嚟 → 保守版照當缺陣（賽前唔知佢返）；上限版知
    back = [(d, rows + (team_game(i, 10, {2: BIG}) if i == 11 else [])) for i, (d, rows) in enumerate(days)]
    f = feats(back, game=11)
    assert f['z_minutes_vacn'] == 1 and f['z_minutes_vacubn'] == 0


def test_absence_streak_buckets():
    days = season(20, absent_from=8)
    f = {g: feats(days, game=g) for g in (9, 11, 14, 19)}
    assert f[9]['z_minutes_vacstreak'] == 1 and f[9]['z_usage_vacn1_reb'] > 0 and f[9]['z_usage_vacn2_reb'] == 0
    assert f[11]['z_minutes_vacstreak'] == 3 and f[11]['z_usage_vacn2_reb'] > 0 and f[11]['z_usage_vacn1_reb'] == 0
    assert f[14]['z_minutes_vacstreak'] == 6 and f[14]['z_usage_vacn6_reb'] > 0
    # 缺咗 11 場仍然係主力（用佢自己最近 10 次上陣計，唔係球隊最近 10 場）
    assert f[19]['z_minutes_vacn'] == 1 and f[19]['z_minutes_vacstreak'] == 11
    assert f[19]['z_usage_vacn6_reb'] == pytest.approx(8 / 14)   # 分母 = 球隊最近 10 場（全部冇佢）每場 14 板


def test_with_without_split_and_shrink():
    star_wo = dict(STAR, REB=12, MIN=34)
    days = []
    for i in range(16):
        players = {1: STAR, 2: BIG, 3: ROLE, 4: ROLE}
        if i in (3, 4):                         # 早段缺過兩場
            players = {1: star_wo, 3: ROLE, 4: ROLE}
        if i >= 13:                             # 而家又缺
            players = {1: star_wo, 3: ROLE, 4: ROLE}
        days.append((day_name(i), team_game(i, 10, players) + team_game(i, 99, {50: ROLE, 51: ROLE}, gid=1000 + i)))
    f = feats(days, game=15)                    # 之前冇 2 號嘅場：3、4、13、14 → n=4
    n, k = 4, 4 / 9
    assert f['z_minutes_won'] == n
    assert f['z_rate_wo_reb'] == pytest.approx(k * (12 / 34 - 6 / 30))
    assert f['z_minutes_wo'] == pytest.approx(k * (34 - 30))
    assert f['z_rate_wo_pts'] == pytest.approx(k * (12 / 34 - 12 / 30))
    g = feats(days, game=12)                    # 今場前一場 2 號有打 → 冇缺陣 → W 全零
    assert g['z_minutes_won'] == 0 and g['z_rate_wo_reb'] == 0


def arrival_days(early=STAR):
    days = []
    for i in range(14):
        players = {1: early if i < 5 else STAR, 3: ROLE, 4: ROLE}
        if 5 <= i < 12:                         # 2 號 5 號場先到
            players[2] = BIG
        days.append((day_name(i), team_game(i, 10, players) + team_game(i, 99, {50: ROLE, 51: ROLE}, gid=1000 + i)))
    return days


def test_without_ignores_games_before_teammate_arrived():
    f = feats(arrival_days(), game=13)          # 冇 2 號：只計 12 號場（0–4 號場佢未到）
    assert f['z_minutes_won'] == 1
    assert f['z_minutes_wo'] == pytest.approx(0) and f['z_rate_wo_reb'] == pytest.approx(0)   # 比較組 = 5–11 號場（同樣 30 分鐘 6 板）
    # 覆核甲 1：加盟前嘅場（0–4）改晒數據，「有佢」比較組都唔准郁
    g = feats(arrival_days(dict(STAR, MIN=40, REB=20, PTS=30)), game=13)
    assert {c: g[c] for c in B.W_COLS} == {c: f[c] for c in B.W_COLS}


def test_hot_streak_rate_only():
    days = []
    for i in range(13):
        st = dict(STAR)                         # 平時 30 分鐘 12 分 6 板
        if i >= 9:
            st.update(MIN=15)                   # 9 號場起分鐘減半、數據照舊 → 每分鐘產出翻倍（已扣分鐘）
        days.append((day_name(i), team_game(i, 10, {1: st, 3: ROLE}) + team_game(i, 99, {50: ROLE}, gid=1000 + i)))
    rows = feats(days)
    rel = ((12 + 5 * .4) / (15 + 5)) / .4 - 1  # 長期 12/30=0.4；每場加 5 分鐘先驗 → +75%
    f = rows[11]                                # 睇 8、9、10：8 號場正常（rel 0）→ 唔係連續
    assert f['z_rate_hot_pts'] == pytest.approx(0, abs=1e-12) and f['z_rate_cold_pts'] == pytest.approx(rel)
    f = rows[12]                                # 睇 9、10、11：三場都高
    assert f['z_rate_hot_pts'] == pytest.approx(rel) and f['z_rate_hot_reb'] == pytest.approx(rel)
    assert rows[7]['z_rate_hot_pts'] == 0       # 之前未夠 3+5 場 → 0
    assert feats(days[:8])[-1]['z_rate_hot_pts'] == 0


def test_columns_pass_queue_guard_and_match_train():
    for c in B.ALL_COLS:
        assert re.fullmatch(B.GUARD, c), c
        assert not set(c.split('_')) & {'sp', 'mkt', 'fair', 'vig', 'devig', 'novig', 'tab', 'ml', 'line'}, c
        assert not re.search(r'odds|price|market|money_?line|implied|overround|dividend|payout|book|spread|handicap|over_?under|threshold', c), c
    assert len(set(B.ALL_COLS)) == len(B.ALL_COLS) == 56 + 25 + 5
    assert len(B.L_COLS) == 25 and set(B.L1_COLS) <= set(B.L_COLS) and len(B.MERGE_COLS) == len(set(B.MERGE_COLS)) == 43
    tree = ast.parse((HERE / 'train.py').read_text(encoding='utf-8'))
    lists, env = {}, {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ('L1', 'L', 'L2', 'UB'):
            lists[node.targets[0].id] = eval(compile(ast.Expression(node.value), 'train.py', 'eval'), {}, env)   # L = L1 + [...]
            env[node.targets[0].id] = lists[node.targets[0].id]
    assert lists == dict(L1=B.L1_COLS, L=B.L_COLS, L2=B.L2_COLS, UB=B.UB_COLS)
    assert set(lists['L'] + lists['L2'] + lists['UB']) == set(B.MERGE_COLS)
    assert set(J.FAMILY) <= set(J.P1_ARMS) and not set(J.FAMILY) & set(J.P2_ARMS)


# ── 第二版：21:00 名單版 ─────────────────────────────────────────
def test_six_cell_probabilities():
    T = B.LIST_TABLE
    assert B.P_OUT[True, 'Out'] == pytest.approx(308 / 352) and B.P_OUT[False, 'none'] == pytest.approx(199 / 3825)
    assert B.P_OUT[True, 'DTD'] == pytest.approx(36 / 98) and B.P_OUT[False, 'Out'] == pytest.approx(44 / 45)
    back = sum(T[True, s][1] for s in B.STATUSES) / sum(sum(T[True, s]) for s in B.STATUSES)
    assert back == pytest.approx(.367, abs=5e-4)                       # 上一場缺陣、今場返咗嚟 36.7%
    assert sum(sum(v) for v in T.values()) == 308 + 44 + 36 + 62 + 99 + 151 + 44 + 1 + 56 + 82 + 199 + 3626
    for truth in (True, False):
        for last in (True, False):
            p = B.p_status(truth, last)
            assert sum(p.values()) == pytest.approx(1)
    assert B.p_status(True, True)['Out'] == pytest.approx(308 / 443)
    assert B.p_status(False, True)['none'] == pytest.approx(151 / 257)
    assert B.p_status(False, False)['Out'] == pytest.approx(1 / 3709)
    assert max(B.P_OUT[True, s] for s in B.STATUSES) < 1                # 上一場缺陣嘅人預計缺陣機會永遠 < 1


def test_simulated_list_reproducible_and_frequencies():
    assert all(B.draw_status(5, 7, True, True) == B.draw_status(5, 7, True, True) for _ in range(3))
    n = 20000
    for truth, last in ((True, True), (False, True), (False, False)):
        got = [B.draw_status(400000 + g, 3, truth, last) for g in range(n)]
        for s, p in B.p_status(truth, last).items():
            assert got.count(s) / n == pytest.approx(p, abs=.012), (truth, last, s)


def test_same_player_same_game_status_never_changes():
    days = season(12, absent_from=10)
    b = B.Builder()
    for d, rows in days[:11]:
        b.add_day(rows)
    rows = days[11][1]
    today = {r['athlete_id'] for r in rows if r['team_id'] == 10}
    last = b.team_games[10, 2025][-1]['box']
    got = {}
    for r in (x for x in rows if x['team_id'] == 10):
        reg, _ = b.regulars(10, 2025, r['athlete_id'])
        for a, s in b.statuses(r, reg, last, today).items():
            assert got.setdefault(a, s) == s                           # 唔理係邊個隊友嗰行
    # 一日之內行次序倒轉，成季結果一樣（浮點加法次序唔同，捨到 1e-9）
    flipped = [(d, list(reversed(rows))) for d, rows in days]

    def key(xs):
        xs = sorted(xs, key=lambda r: (r['game_id'], r['player_id']))
        return [{k: round(v, 9) if isinstance(v, float) else v for k, v in r.items()} for r in xs]
    assert key(B.run(flipped, 2025)) == key(B.run(days, 2025))


def returning_days():
    """2 號 8–11 號場缺陣，12、13 號場返嚟。"""
    days = []
    for i in range(14):
        players = {1: STAR, 2: BIG, 3: ROLE, 4: ROLE, 5: ROLE, 6: ROLE}
        if 8 <= i <= 11:
            players.pop(2)
        days.append((day_name(i), team_game(i, 10, players) + team_game(i, 99, {50 + j: ROLE for j in range(5)}, gid=1000 + i)))
    return days


def test_returning_teammate_lowers_share():
    days = returning_days()
    real = simulated_list(days)
    real[day_name(12), 10] = {a: 'none' for a in real[day_name(12), 10]}   # 返嚟嗰場名單冇列佢（最常見：151/257）
    rows = [r for r in B.run(days, 2025, real=real) if r['player_id'] == 1]
    f = rows[12]                                # 上一場（11）冇打、今場返嚟
    assert f['z_minutes_gvacn'] == 1 and f['z_minutes_vacubn'] == 0
    p2, p_role = B.P_OUT[True, 'none'], B.P_OUT[False, 'none']
    assert f['z_minutes_ldelta'] == pytest.approx((p2 - 1) * 25 + 4 * p_role * 20) and f['z_minutes_ldelta'] < 0
    assert f['z_minutes_ldeltagrp'] == pytest.approx((p2 - 1) * 25)    # 2 號同本人都係 C
    assert f['z_usage_ldelta_reb'] < 0 and f['z_usage_ldelta_pts'] < 0
    assert f['z_minutes_lvac'] < f['z_minutes_gvac']                    # 預計空出 < 「上一場缺陣＝今場缺陣」
    g = rows[13]                                # 上一場有打：變化項只可以 ≥ 0
    assert g['z_minutes_ldelta'] >= 0 and g['z_minutes_gvacn'] == 0
    # 模擬名單：無論抽到乜，返嚟嗰個人自己嗰份一定減（P_OUT[上一場缺陣, ·] < 1，見六格測試）
    sim = feats(days, game=12)
    assert sim['z_minutes_ldeltagrp'] < 0


def test_forward_center_same_group():
    big_f = dict(BIG, pos='F')                  # 似 Jalen Smith（F）；本人 1 號係 C（似 Claxton）
    days = []
    for i in range(12):
        players = {1: STAR, 2: big_f, 3: ROLE, 4: ROLE}
        if i >= 10:
            players.pop(2)
        days.append((day_name(i), team_game(i, 10, players) + team_game(i, 99, {50: ROLE, 51: ROLE}, gid=1000 + i)))
    f = feats(days, game=11)
    assert f['z_usage_vacpos_reb'] == 0                                 # 舊口徑：F ≠ C，嗰格係 0
    assert f['z_minutes_gvacgrp'] == pytest.approx(25) and f['z_minutes_gvacbig'] == pytest.approx(25)
    assert f['z_minutes_lvacgrp'] > 0 and f['z_usage_lvacgrp_reb'] > 0
    g = feats(days, pid=3, game=11)                                     # 後衛：唔同組
    assert g['z_minutes_gvacgrp'] == 0 and g['z_minutes_gvacsml'] == 0 and g['z_minutes_gvacbig'] == pytest.approx(25)


def simulated_list(days):
    """按 draw_status 寫一份「真名單」：同模擬一模一樣，用嚟驗兩條路行同一條砌欄程式。"""
    real, last, seen = {}, {}, {}
    for d, rows in days:
        teams = {}
        for r in rows:
            teams.setdefault((r['team_id'], r['game_id']), set()).add(r['athlete_id'])
        for (t, gid), today in teams.items():
            prev = last.get(t, set())
            real[d, t] = {a: B.draw_status(gid, a, a not in today, a not in prev) for a in seen.get(t, set())}
            seen.setdefault(t, set()).update(today)
            last[t] = today
    return real


def test_real_list_uses_same_builder_as_simulation():
    days = season(14, absent_from=10)
    real = simulated_list(days)
    sim, got = B.run(days, 2025), B.run(days, 2025, real=real)
    assert sim == got                                                   # 同一條砌欄程式：狀態一樣 → 每格一樣
    # 真名單改一個人嘅狀態：只有 L 欄郁
    d = day_name(12)
    for status in ('Out', 'none'):
        alt = {k: dict(v) for k, v in real.items()}
        alt[d, 10][2] = status
        x = [r for r in B.run(days, 2025, real=alt) if r['date'] == d and r['player_id'] == 1][0]
        y = [r for r in sim if r['date'] == d and r['player_id'] == 1][0]
        assert {c: x[c] for c in B.ALL_COLS if c not in B.L_COLS} == {c: y[c] for c in B.ALL_COLS if c not in B.L_COLS}
        assert x['z_minutes_lvac'] == pytest.approx(25 * B.P_OUT[True, status] + sum(
            20 * B.P_OUT[False, real[d, 10].get(a, 'none')] for a in (3, 4, 5, 6)))
    # 冇名單嘅場唔出行（唔准靜靜雞退返模擬）
    gap = {k: v for k, v in real.items() if k != (d, 10)}
    out = B.run(days, 2025, real=gap)
    assert not [r for r in out if r['date'] == d and r['team_id'] == 10] and [r for r in out if r['date'] == d and r['team_id'] == 99]


# ── 判官：家族固定、跨單唔崩、殘缺資料即停 ────────────────────────
def test_holm_family_fixed_never_shrinks(monkeypatch):
    assert J.FAMILY == ('L',)
    assert J.family_adjust({}) == {'L': 1.}                             # 冇訓練到 → p = 1，唔會跌出家族
    with pytest.raises(SystemExit):
        J.family_adjust({'L1': .01})                                    # 只報臂唔准入家族
    monkeypatch.setattr(J, 'FAMILY', ('V', 'W', 'N', 'S'))              # 覆核甲 2 個例：四臂家族、只開一臂
    assert J.family_adjust({'V': .02})['V'] == pytest.approx(.08)


def test_cross_compare_reports_missing_arm_without_crash():
    pairs = J.cross_pairs(['base'], list(J.P2_ARMS))
    assert [p[:2] for p in pairs] == list(J.CROSS) and all('p1 冇 L' in why for _, _, why in pairs)
    assert all(not why for _, _, why in J.cross_pairs(list(J.P1_ARMS), list(J.P2_ARMS)))


def write_pred(path, rows, arms=('base', 'L')):
    cols = ['game_id', 'date', 'player_id', 'season', 'stat', 'y', 'MIN', 'l0', 'l1', 'l2', *J.FLAGS]
    cols += [f'{k}_{a}' for a in arms for k in ('p0', 'p1', 'p2', 'mu', 'nll', 'em')]
    with gzip.open(path, 'wt', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for r in rows:
            w.writerow({**{c: '0' for c in J.FLAGS}, **{f'{k}_{a}': v for a in arms for k, v in
                                                        dict(p0=.6, p1=.5, p2=.4, mu=10, nll=2, em=30).items()}, **r})


def one_game(gid='1', pid='2', date='2025-01-10', season='2025', stats=J.STATS):
    return [dict(game_id=gid, date=date, player_id=pid, season=season, stat=s, y=10, MIN=30, l0=8, l1=10, l2=12) for s in stats]


def test_judge_stops_on_incomplete_or_bad_rows(tmp_path):
    p = tmp_path / 'ok.csv.gz'
    write_pred(p, one_game())
    assert J.read(str(p), True).per                                     # 試行：齊四項就讀得
    with pytest.raises(SystemExit):
        J.read(str(p), False)                                           # 正式：唔齊五季 EXPECT 行數
    bad = {'missing_stat': one_game(stats=J.STATS[:3]), 'bad_date': one_game(date='2025-02-30'),
           'season': one_game(season='2024'), 'id': one_game(gid='x1'),
           'mixed_date': one_game()[:3] + one_game(date='2025-01-11')[3:]}
    for name, rows in bad.items():
        q = tmp_path / f'{name}.csv.gz'
        write_pred(q, rows)
        with pytest.raises(SystemExit):
            J.read(str(q), True)


def write_lines(path, n, skip=()):
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, ['date', 'game', 'player', 'stat', 'line', 'over', 'under', 'y', 'm'])
        w.writeheader()
        for i in range(n):
            if i not in skip:
                w.writerow(dict(date=f'2026-11-{5 + i % 20:02d}', game=f'g{i}', player=i, stat='PTS', line=10.5, over=1.9, under=1.9, y=i % 2, m=.5))


def test_profit_stops_when_line_sets_differ(tmp_path, capsys):
    write_lines(tmp_path / 'lines_base.csv', 60)
    write_lines(tmp_path / 'lines_L.csv', 60, skip={59})                # 模擬寫漏最後一行
    with pytest.raises(SystemExit):
        J.profit_mode([str(tmp_path)])
    assert '線集合唔一樣' in capsys.readouterr().out


def test_power_requires_every_test_row():
    assert P.complete([(1, 2), (1, 3)], [(1, 2), (1, 3), (9, 9)]) is None
    assert '1 個球員場次配唔到' in P.complete([(1, 2), (1, 3)], [(1, 2)])
    assert P.Z_FAM == pytest.approx(1.645, abs=1e-3)                    # 家族 = L 一個
