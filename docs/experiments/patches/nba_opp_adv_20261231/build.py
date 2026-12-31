"""EXP-20261231-02：對手實力（O）、對位防守球員（D）、正選／後備（B）、進階本人數據（A）新欄（本機砌，唔上網）。

用法（外置碟 venv，`-I`）：
  python -I build.py --player <hoopR>/player --team <hoopR>/team --year 2026 --out <新資料夾>
讀 player_box_{year-1,year}.parquet 同 team_box_{year-1,year}.parquet（兩季都要有，冇就停），寫 <out>/adv.<year>.csv：
  game_id, date, player_id, team_id, z_… 新欄（85 個）。
每個 season_type 2/3、MIN > 0、兩隊都係 1–30 號嘅球員場次一行 —— 係 EXP-20261224-47 新底樣本嘅超集；
pack.py 用 game_id＋player_id 左接新底表（EXP-20261231-01 隊友缺陣單亦用同一對 key 接）。

嚴格賽前：同一日所有賽事計完先入歷史；今場只用「邊隊、對邊隊、日期、本人位置（冇往績先用今場）」。
唯一例外係 KNOWN 組（z_minutes_sbknown／z_minutes_sbk_exp／z_rate_sbk_exp_*）用今場真正選，只做上限、只報，唔入 final 上載檔。
冇賠率、冇讓分。hoopR 日期係美國比賽日；留底日（dev_inventory）同 dev 截止係悉尼日。美國日 d 要 d 本身同翌日 d+1
都唔係留底日、而且 d+1 ≤ 2026-11-30 先留（同 nba_engine_audit_20261226/measure.py us_day_ok 一樣），一載入就剷，連歷史都唔入。
得分核對一定做：team box 缺檔或者缺 team_score 就停（唔准無聲跳過）；對唔到嘅場 > 2%（最少 3 場）都停，閘唔放寬。
"""
import argparse
import sys
from collections import defaultdict, deque
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
HOLDOUT = frozenset(('2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'))   # 悉尼日 = dev_inventory.NBA_HOLDOUT_DAYS（main() 核對）
DEV_END = '2026-11-30'                                                           # 悉尼日 = dev_inventory.CUTOFF − 1 日

REN = dict(minutes='MIN', points='PTS', rebounds='REB', assists='AST', three_point_field_goals_made='FG3M', field_goals_attempted='FGA',
           three_point_field_goals_attempted='FG3A', free_throws_attempted='FTA', field_goals_made='FGM', free_throws_made='FTM',
           offensive_rebounds='OREB', defensive_rebounds='DREB', turnovers='TOV', steals='STL', blocks='BLK', fouls='PF')
NUM = list(REN.values())
POS = {'PG': 'G', 'SG': 'G', 'G': 'G', 'GF': 'F', 'SF': 'F', 'PF': 'F', 'F': 'F', 'FC': 'C', 'C': 'C'}   # 同新底一樣
STATS = ('PTS', 'REB', 'AST', 'FG3M')

# 收縮同窗口（跑之前定死，唔准睇結果再調）
K_TEAM = 8.0        # 球隊比率：當 8 場聯盟平均
MIN_LEAGUE = 200    # 當季聯盟累積 ≥200 隊場先用當季，否則用上季
K_PLAYER = 5.0      # 本人比率：當 5 場同位置聯盟平均
MIN_POS = 2000
HALF = 25.0         # 本人指數衰減半衰期（場）
HIST = 100          # 本人最多睇近 100 場
K_PM = 120.0        # 正選／後備每分鐘產出：120 分鐘自己整體每分鐘
K_MIN = 3.0         # 正選／後備分鐘：3 場自己整體平均
HALF_START = 3.0    # 今場正選機會：近況半衰期 3 場，先驗 0.5 當 1 場
K_ONOFF = 8.0       # 對手主力上／唔上場差：唔上場 8 場先算一半
MIN_REG = 10.0      # 對位主力：對手近 10 場平均 ≥10 分鐘
MIN_ANCHOR = 20.0   # 防守核心：≥20 分鐘
BAD_MAX = .02       # 得分對唔到 team_box 嘅場多過 2%（最少 3 場）= 來源問題，停

TEAM_DEFAULT = dict(orb=.24, drb=.76, efg=.52, ftr=.25, tpar=.38, tov=.135, miss=.50, ast=.60)   # 只喺完全冇聯盟數時用（測試）
PLAYER_DEFAULT = dict(usg=.19, ts=.56, orb=.05, drb=.15, ast=.13, tov=.12, tpar=.38, ftr=.25, stl=.015, blk=.015, pf=.08,
                      pm_PTS=.45, pm_REB=.18, pm_AST=.10, pm_FG3M=.05)
STAT_DEFAULT = dict(PTS=1.12, REB=.44, AST=.25, FG3M=.12)                                          # 每回合讓出

O_COLS = ([f'z_rate_tm_{k}' for k in ('orb', 'drb', 'efg', 'ftr', 'tpar', 'tov', 'miss', 'ast', 'missf')]
          + [f'z_opp_tr_{k}' for k in ('orb', 'drb', 'orb10', 'drb10', 'miss', 'efga', 'ftra', 'tpara', 'tovf', 'missf', 'asta')]
          + [f'z_opp_mx_{k}' for k in ('orb', 'drb', 'efg', 'ftr', 'tpar', 'tov', 'ast', 'ownch', 'oppch', 'treb', 'preb', 'prebr')])
D_COLS = [f'z_opp_dv_{k}' for k in ('none', 'min', 'stl', 'blk', 'drb', 'pf', 'out', 'outmin', 'anc', 'ancout',
                                     'onoff_pts', 'onoff_reb', 'onoff_ast', 'onoff_fg3m')]
B_COLS = ([f'z_minutes_sb_{k}' for k in ('st', 'bn', 'nst', 'nbn', 'p', 'exp')]
          + [f'z_rate_sb_{w}_{s.lower()}' for w in ('st', 'bn', 'exp') for s in STATS])
K_COLS = ['z_minutes_sbknown', 'z_minutes_sbk_exp'] + [f'z_rate_sbk_exp_{s.lower()}' for s in STATS]
A_COLS = ['z_usage_adv', 'z_usage_adv10'] + [f'z_rate_adv_{k}' for k in ('ts', 'ts10', 'orb', 'orb10', 'drb', 'drb10', 'ast', 'ast10',
                                                                          'tov', 'tpar', 'ftr', 'stl', 'blk')]
GROUPS = dict(O=O_COLS, D=D_COLS, B=B_COLS, A=A_COLS, K=K_COLS)
ALL_COLS = O_COLS + D_COLS + B_COLS + A_COLS + K_COLS
KEYS = ['game_id', 'date', 'player_id', 'team_id']
assert len(ALL_COLS) == len(set(ALL_COLS)) == 85


# ── 載入 ────────────────────────────────────────────────────────────────────
def us_day_ok(day):
    """美國比賽日 day（'YYYY-MM-DD'）：本身同翌日悉尼日都唔係留底日、翌日悉尼日 ≤ DEV_END 先用。"""
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    return day not in HOLDOUT and nxt not in HOLDOUT and nxt <= DEV_END


def score_check(p, team):
    """球員得分加埋對 team box。回傳 (對唔到嘅場, 核咗幾多場)。team 缺欄 = 錯，唔准當「冇核」。"""
    need = {'game_id', 'team_id', 'team_score'}
    if team is None or not need <= set(team.columns):
        raise ValueError(f'team box 缺欄 {sorted(need - set(getattr(team, "columns", [])))}：唔核得分唔准砌')
    team = team[['game_id', 'team_id', 'team_score']].drop_duplicates(['game_id', 'team_id'])
    team = team[pd.to_numeric(team.team_id, errors='coerce').between(1, 30)].astype(dict(game_id='int64', team_id='int64'))
    pts = p.groupby(['game_id', 'team_id']).PTS.sum()
    ts = pd.to_numeric(team.set_index(['game_id', 'team_id']).team_score, errors='coerce')
    diff = (pts - ts.reindex(pts.index)).abs()
    bad = {g for (g, _), v in diff.items() if not v <= .5}                         # 對唔到（包括 team_box 冇呢場 = NaN）都當 bad
    return bad, int(p.game_id.nunique())


def clean(p, season, team=None, info=None):
    """hoopR 球員 box → 計得嘅行。team（team_box）只用嚟核得分：球員得分加埋 ≠ 球隊得分嘅場，成場唔入歷史（標 bad）。
    team=None 只畀合成測試用；load() 一定傳 team。info（dict）會寫入 games／checked／bad。"""
    p = p.rename(columns=REN).copy()
    p['date'] = p.game_date.astype(str).str[:10]
    ok = {d: us_day_ok(d) for d in p.date.unique()}
    p = p[p.date.map(ok).astype(bool)]                                           # 美國日或翌日悉尼日係留底日、dev 截止後：一載入就剷
    p = p[p.season_type.isin([2, 3]) & (p.MIN.fillna(0) > 0)
          & p.team_id.between(1, 30) & p.opponent_team_id.between(1, 30)].copy()   # 剔全明星／表演隊
    p[NUM] = p[NUM].fillna(0).astype(float)
    p['season'] = int(season)
    p['pos'] = p.athlete_position_abbreviation.map(POS).fillna('F')
    p['starter'] = p.starter.fillna(False).astype(bool).astype(float)
    p = p.drop_duplicates(['game_id', 'athlete_id'])
    p = p[p.groupby('game_id').team_id.transform('nunique') == 2].copy()
    for c in ('game_id', 'athlete_id', 'team_id', 'opponent_team_id'):
        p[c] = p[c].astype('int64')
    p['bad'] = False
    if team is not None:
        bad, checked = score_check(p, team)
        if len(bad) > max(3, BAD_MAX * checked):
            raise ValueError(f'{season} 季 {len(bad)}／{checked} 場得分對唔到 team_box，多過 2%：先用 scorecheck.py 查，閘唔放寬')
        p['bad'] = p.game_id.isin(bad)
        if info is not None:
            info.update(games=checked, checked=checked, bad=len(bad))
    keep =['game_id', 'season', 'season_type', 'date', 'athlete_id', 'team_id', 'opponent_team_id', 'starter', 'pos', 'bad', *NUM]
    return p[keep].reset_index(drop=True)


def read_parquet(path):
    if not Path(path).exists():
        raise FileNotFoundError(f'{path} 唔存在：唔砌')
    return pd.read_parquet(path)


def load(player_dir, team_dir, year, read=read_parquet):
    """讀上季同本季。球員、team box 四個檔全部要有；回傳 (box, 逐季得分核對 [{season, games, checked, bad}])。
    read 只畀測試換（測試唔讀 parquet）。"""
    if not team_dir:
        raise ValueError('一定要畀 --team：冇得分核對唔准砌')
    out, checks = [], []
    for y in (year - 1, year):
        info = dict(season=y)
        out.append(clean(read(Path(player_dir) / f'player_box_{y}.parquet'), y, read(Path(team_dir) / f'team_box_{y}.parquet'), info))
        if info.get('checked') != info.get('games') or not info.get('games'):
            raise ValueError(f'{y} 季得分核對冇做齊：{info}')
        checks.append(info)
    return pd.concat(out, ignore_index=True), checks


# ── 計法 ────────────────────────────────────────────────────────────────────
def shrink(num, den, prior, prior_den, k):
    d = den + k * prior_den
    return (num + k * prior_den * prior) / d if d > 0 else prior


def log5(a, b, lg):
    """兩邊比率用賠率比合埋（a = 本隊，b = 對手讓出，lg = 聯盟）。"""
    c = lambda v: min(max(v, 1e-4), 1 - 1e-4)  # noqa: E731
    a, b, lg = c(a), c(b), c(lg)
    o = a / (1 - a) * b / (1 - b) / (lg / (1 - lg))
    return o / (1 + o)


def possessions(o):
    return o['FGA'] + .44 * o['FTA'] + o['TOV'] - o['OREB']


def team_parts(o, d, P):
    """o 隊進攻、d 隊防守嗰邊嘅 (分子, 分母)。"""
    return dict(orb=(o['OREB'], o['OREB'] + d['DREB']), drb=(o['DREB'], o['DREB'] + d['OREB']),
                efg=(o['FGM'] + .5 * o['FG3M'], o['FGA']), ftr=(o['FTA'], o['FGA']), tpar=(o['FG3A'], o['FGA']),
                tov=(o['TOV'], P), miss=(o['FGA'] - o['FGM'] + .44 * (o['FTA'] - o['FTM']), P), ast=(o['AST'], o['FGM']))


def player_parts(r, tm, op, P):
    f = r['MIN'] / (tm['MIN'] / 5) if tm['MIN'] > 0 else 0.
    load_ = r['FGA'] + .44 * r['FTA'] + r['TOV']
    out = dict(usg=(load_, f * (tm['FGA'] + .44 * tm['FTA'] + tm['TOV'])), ts=(r['PTS'], 2 * (r['FGA'] + .44 * r['FTA'])),
               orb=(r['OREB'], f * (tm['OREB'] + op['DREB'])), drb=(r['DREB'], f * (tm['DREB'] + op['OREB'])),
               ast=(r['AST'], max(f * tm['FGM'] - r['FGM'], 0.)), tov=(r['TOV'], load_), tpar=(r['FG3A'], r['FGA']),
               ftr=(r['FTA'], r['FGA']), stl=(r['STL'], f * P), blk=(r['BLK'], f * (op['FGA'] - op['FG3A'])), pf=(r['PF'], r['MIN']))
    out.update({f'pm_{s}': (r[s], r['MIN']) for s in STATS})
    return out


def _add(acc, key, num, den):
    v = acc.setdefault(key, [0., 0., 0])
    v[0] += num
    v[1] += den
    v[2] += 1


class State:
    """所有歷史；只喺 update() 加（一日完咗先加）。"""

    def __init__(self):
        self.tg = defaultdict(list)                          # (隊, 季) → 每場紀錄
        self.lt, self.ls, self.lp = {}, {}, {}               # 聯盟：季 → 球隊比率；季 → 每回合讓出；(季, 位置) → 本人比率
        self.plog = defaultdict(list)                        # 球員 → 每場紀錄（舊 → 新）
        self.roster = defaultdict(lambda: deque(maxlen=10))  # (隊, 季) → 近 10 場 {球員: 分鐘}

    @staticmethod
    def _prior(acc, keys, key, min_n, default):
        """當季夠數用當季，否則上季，再唔得就當季有幾多用幾多，都冇就 default。回傳 (率, 每場分母)。"""
        cur, prev = keys
        for k, need in ((cur, min_n), (prev, 1), (cur, 1)):
            v = acc.get(k, {}).get(key)
            if v and v[2] >= need and v[1] > 0:
                return v[0] / v[1], v[1] / v[2]
        return default, 1.0

    def team_prior(self, season, key):
        return self._prior(self.lt, (season, season - 1), key, MIN_LEAGUE, TEAM_DEFAULT[key])

    def stat_prior(self, season, s):
        return self._prior(self.ls, (season, season - 1), s, MIN_LEAGUE, STAT_DEFAULT[s])[0]

    def pos_prior(self, season, pos, key):
        return self._prior(self.lp, ((season, pos), (season - 1, pos)), key, MIN_POS, PLAYER_DEFAULT[key])

    def update(self, today):
        games = today.groupby(['game_id', 'team_id'])[NUM].sum()
        sums = {k: dict(zip(NUM, v)) for k, v in zip(games.index, games.to_numpy())}
        meta = today.groupby('game_id').agg(kind=('season_type', 'first'), bad=('bad', 'any'), season=('season', 'first'))
        teams = today.groupby('game_id').team_id.unique()
        ctx = {}
        for gid, two in teams.items():
            if meta.bad[gid]:
                continue
            season, regular = int(meta.season[gid]), int(meta.kind[gid]) == 2
            a, b = int(two[0]), int(two[1])
            P = (possessions(sums[gid, a]) + possessions(sums[gid, b])) / 2
            for x, y in ((a, b), (b, a)):
                o, d = sums[gid, x], sums[gid, y]
                rec = dict(date=today.date.iloc[0], P=P, o=team_parts(o, d, P), d=team_parts(d, o, P),
                           allowed={s: d[s] for s in STATS},
                           players={int(r.athlete_id): r.MIN for r in today[(today.game_id == gid) & (today.team_id == x)].itertuples()})
                self.tg[x, season].append(rec)
                self.roster[x, season].append(rec['players'])
                ctx[gid, x] = (o, d, P)
                if regular:
                    lt = self.lt.setdefault(season, {})
                    for k, (n, dn) in rec['o'].items():
                        _add(lt, k, n, dn)
                    ls = self.ls.setdefault(season, {})
                    for s in STATS:
                        _add(ls, s, d[s], P)
        for r in today.to_dict('records'):
            key = (r['game_id'], int(r['team_id']))
            if key not in ctx:
                continue
            o, d, P = ctx[key]
            parts = player_parts(r, o, d, P)
            self.plog[int(r['athlete_id'])].append(dict(date=r['date'], season=int(r['season']), team=int(r['team_id']), pos=r['pos'],
                                                       starter=float(r['starter']), MIN=r['MIN'], parts=parts, **{s: r[s] for s in STATS}))
            if int(r['season_type']) == 2:
                lp = self.lp.setdefault((int(r['season']), r['pos']), {})
                for k, (n, dn) in parts.items():
                    _add(lp, k, n, dn)


def team_rate(recs, side, key, prior):
    n = sum(x[side][key][0] for x in recs)
    d = sum(x[side][key][1] for x in recs)
    return shrink(n, d, prior[0], prior[1], K_TEAM)


def player_rate(past, key, prior, last=None):
    """past 新 → 舊。last=None：指數衰減；last=N：近 N 場等權。都向同位置聯盟收縮 K_PLAYER 場。"""
    rows = past[:last] if last else past
    w = [1.] * len(rows) if last else [.5 ** (i / HALF) for i in range(len(rows))]
    n = sum(a * x['parts'][key][0] for a, x in zip(w, rows))
    d = sum(a * x['parts'][key][1] for a, x in zip(w, rows))
    return shrink(n, d, prior[0], prior[1], K_PLAYER)


def team_block(S, season, T, O):
    own, opp = S.tg[T, season], S.tg[O, season]
    pr = {k: S.team_prior(season, k) for k in TEAM_DEFAULT}
    lg = {k: v[0] for k, v in pr.items()}
    me = {k: team_rate(own, 'o', k, pr[k]) for k in TEAM_DEFAULT}
    me['missf'] = team_rate(own, 'd', 'miss', pr['miss'])
    th = {k: team_rate(opp, 'o', k, pr[k]) for k in ('orb', 'drb', 'miss')}
    th.update({k + '10': team_rate(opp[-10:], 'o', k, pr[k]) for k in ('orb', 'drb')})
    th.update({k + 'a': team_rate(opp, 'd', k, pr[k]) for k in ('efg', 'ftr', 'tpar', 'ast')})
    th['tovf'], th['missf'] = team_rate(opp, 'd', 'tov', pr['tov']), team_rate(opp, 'd', 'miss', pr['miss'])
    f = {f'z_rate_tm_{k}': v for k, v in me.items()}
    f.update({f'z_opp_tr_{k}': v for k, v in th.items()})
    mx = dict(orb=log5(me['orb'], 1 - th['drb'], lg['orb']), drb=1 - log5(th['orb'], 1 - me['drb'], lg['orb']),
              efg=log5(me['efg'], th['efga'], lg['efg']), ftr=me['ftr'] * th['ftra'] / lg['ftr'], tpar=log5(me['tpar'], th['tpara'], lg['tpar']),
              tov=me['tov'] * th['tovf'] / lg['tov'], ast=log5(me['ast'], th['asta'], lg['ast']),
              ownch=me['miss'] * th['missf'] / lg['miss'], oppch=th['miss'] * me['missf'] / lg['miss'])
    mx['treb'] = 100 * (mx['ownch'] * mx['orb'] + mx['oppch'] * mx['drb'])
    f.update({f'z_opp_mx_{k}': v for k, v in mx.items()})
    return f, me, mx


def defender_block(S, season, O, pos):
    last = list(S.roster[O, season])
    f = {c: 0. for c in D_COLS}
    pr = {k: S.pos_prior(season, pos, k) for k in ('stl', 'blk', 'drb', 'pf')}
    f.update(z_opp_dv_none=1., z_opp_dv_stl=pr['stl'][0], z_opp_dv_blk=pr['blk'][0], z_opp_dv_drb=pr['drb'][0],
             z_opp_dv_pf=36 * pr['pf'][0], z_opp_dv_anc=1.)
    if not last:
        return f
    m = defaultdict(float)
    for g in last:
        for a, mn in g.items():
            m[a] += mn / len(last)
    m = {a: v for a, v in m.items() if S.plog[a][-1]['team'] == O}            # 最近一場代表 O 先算：已轉走嘅唔當主力、唔當缺陣
    pos_of = lambda a: S.plog[a][-1]['pos']  # noqa: E731
    absent = [a for a in m if a not in last[-1]]
    f['z_opp_dv_outmin'] = sum(m[a] for a in absent if pos_of(a) == pos)
    # 防守核心：≥20 分鐘入面，抄截、封阻、防守籃板率（各自除同位置聯盟）平均最高
    comp = {}
    for a in m:
        if m[a] >= MIN_ANCHOR:
            past, p = S.plog[a][-HIST:][::-1], pos_of(a)
            comp[a] = np.mean([player_rate(past, k, S.pos_prior(season, p, k)) / S.pos_prior(season, p, k)[0] for k in ('stl', 'blk', 'drb')])
    if comp:
        anc = max(comp, key=lambda a: (comp[a], -a))
        f['z_opp_dv_anc'], f['z_opp_dv_ancout'] = comp[anc], float(anc not in last[-1])
    cand = [a for a in m if pos_of(a) == pos and m[a] >= MIN_REG]
    if not cand:
        return f
    dv = max(cand, key=lambda a: (m[a], -a))
    past = S.plog[dv][-HIST:][::-1]
    f.update(z_opp_dv_none=0., z_opp_dv_min=m[dv], z_opp_dv_out=float(dv not in last[-1]),
             z_opp_dv_stl=player_rate(past, 'stl', pr['stl']), z_opp_dv_blk=player_rate(past, 'blk', pr['blk']),
             z_opp_dv_drb=player_rate(past, 'drb', pr['drb']), z_opp_dv_pf=36 * player_rate(past, 'pf', pr['pf']))
    recs = S.tg[O, season]
    first = min((x['date'] for x in recs if dv in x['players']), default=None)
    on = [x for x in recs if dv in x['players']]
    off = [x for x in recs if dv not in x['players'] and first is not None and x['date'] >= first]
    if on and off:
        w = len(off) / (len(off) + K_ONOFF)
        for s in STATS:
            rate = lambda z: sum(x['allowed'][s] for x in z) / max(sum(x['P'] for x in z), 1e-9)  # noqa: E731
            f[f'z_opp_dv_onoff_{s.lower()}'] = w * (rate(on) - rate(off)) / S.stat_prior(season, s)
    return f


def _ratio(num, den, fallback):
    return num / den if den > 0 else fallback


def starter_block(S, season, past, pos, known):
    w = [.5 ** (i / HALF) for i in range(len(past))]
    st = [x['starter'] for x in past]
    pr = {s: S.pos_prior(season, pos, f'pm_{s}')[0] for s in STATS}
    W, M = sum(w), sum(a * x['MIN'] for a, x in zip(w, past))
    m_all = _ratio(M + K_MIN * 24., W + K_MIN, 24.)
    pm_all = {s: _ratio(sum(a * x[s] for a, x in zip(w, past)) + K_PM * pr[s], M + K_PM, pr[s]) for s in STATS}
    f = {}
    for tag, flag in (('st', 1.), ('bn', 0.)):
        ww = [a for a, s in zip(w, st) if s == flag]
        rows = [x for x, s in zip(past, st) if s == flag]
        mm = sum(a * x['MIN'] for a, x in zip(ww, rows))
        f[f'z_minutes_sb_{tag}'] = _ratio(mm + K_MIN * m_all, sum(ww) + K_MIN, m_all)        # 冇呢類場就等於自己整體
        for s in STATS:
            f[f'z_rate_sb_{tag}_{s.lower()}'] = _ratio(sum(a * x[s] for a, x in zip(ww, rows)) + K_PM * pm_all[s], mm + K_PM, pm_all[s])
    cur = [x for x in past if x['season'] == season]
    f['z_minutes_sb_nst'] = float(sum(x['starter'] == 1. for x in cur))
    f['z_minutes_sb_nbn'] = float(sum(x['starter'] == 0. for x in cur))
    v = [.5 ** (i / HALF_START) for i in range(min(len(past), 20))]
    p = (sum(a * s for a, s in zip(v, st)) + .5) / (sum(v) + 1)
    f['z_minutes_sb_p'] = p

    def expect(q, tag):
        f[f'z_minutes_{tag}_exp'] = q * f['z_minutes_sb_st'] + (1 - q) * f['z_minutes_sb_bn']
        for s in STATS:
            k = s.lower()
            f[f'z_rate_{tag}_exp_{k}'] = (q * f['z_minutes_sb_st'] * f[f'z_rate_sb_st_{k}']
                                          + (1 - q) * f['z_minutes_sb_bn'] * f[f'z_rate_sb_bn_{k}'])
    expect(p, 'sb')
    expect(known, 'sbk')                                  # 只報：今場真正選
    f['z_minutes_sbknown'] = known
    return f


def advanced_block(S, season, past, pos):
    pr = {k: S.pos_prior(season, pos, k) for k in ('usg', 'ts', 'orb', 'drb', 'ast', 'tov', 'tpar', 'ftr', 'stl', 'blk')}
    f = dict(z_usage_adv=player_rate(past, 'usg', pr['usg']), z_usage_adv10=player_rate(past, 'usg', pr['usg'], 10))
    for k in ('ts', 'orb', 'drb', 'ast'):
        f[f'z_rate_adv_{k}'], f[f'z_rate_adv_{k}10'] = player_rate(past, k, pr[k]), player_rate(past, k, pr[k], 10)
    for k in ('tov', 'tpar', 'ftr', 'stl', 'blk'):
        f[f'z_rate_adv_{k}'] = player_rate(past, k, pr[k])
    return f


def features(box, year):
    """box = clean() 之後兩季合埋。回傳 year 季每個球員場次一行。"""
    box = box.sort_values(['date', 'game_id', 'team_id', 'athlete_id'], kind='stable')
    S, out = State(), []
    for day, today in box.groupby('date', sort=True):
        season = int(today.season.iloc[0])
        if season == year:
            tcache, dcache = {}, {}
            for r in today.to_dict('records'):
                pid, T, O = int(r['athlete_id']), int(r['team_id']), int(r['opponent_team_id'])
                past = S.plog[pid][-HIST:][::-1]
                pos = past[0]['pos'] if past else r['pos']
                if (T, O) not in tcache:
                    tcache[T, O] = team_block(S, season, T, O)
                tf, me, mx = tcache[T, O]
                if (O, pos) not in dcache:
                    dcache[O, pos] = defender_block(S, season, O, pos)
                f = dict(game_id=int(r['game_id']), date=day, player_id=pid, team_id=T, **tf, **dcache[O, pos])
                f.update(advanced_block(S, season, past, pos))
                f.update(starter_block(S, season, past, pos, float(r['starter'])))
                p_orb, p_drb = f['z_rate_adv_orb'], f['z_rate_adv_drb']
                f['z_opp_mx_preb'] = 100 * (p_orb * mx['ownch'] * _ratio(mx['orb'], me['orb'], 1.)
                                            + p_drb * mx['oppch'] * _ratio(mx['drb'], me['drb'], 1.))   # 本隊率 0（只會喺冇收縮時出現）當冇調整
                typical = 100 * (p_orb * me['miss'] + p_drb * me['missf'])
                f['z_opp_mx_prebr'] = f['z_opp_mx_preb'] / typical if typical > 0 else 1.
                out.append(f)
        S.update(today)
    cols = KEYS + ALL_COLS
    t = pd.DataFrame(out, columns=cols)
    if len(t) and (t[ALL_COLS].isna().any().any() or not np.isfinite(t[ALL_COLS].to_numpy(float)).all()):
        raise ValueError('有缺值：' + str([c for c in ALL_COLS if t[c].isna().any()]))
    return t


def check_repo():
    sys.path.insert(0, str(REPO / '.agents/skills/shared_wong_choi'))
    import dev_inventory
    assert set(dev_inventory.NBA_HOLDOUT_DAYS) == HOLDOUT, '留底日同 dev_inventory 唔一樣'
    assert str(dev_inventory.CUTOFF) == '2026-12-01', 'dev 截止日同 dev_inventory 唔一樣'


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--player', required=True)
    ap.add_argument('--team', required=True)
    ap.add_argument('--year', type=int, required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    check_repo()
    assert 2003 <= a.year <= 2027
    box, checks = load(a.player, a.team, a.year)
    t = features(box, a.year)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f'adv.{a.year}.csv'
    if target.exists():
        raise SystemExit(f'{target} 已存在，唔覆寫')
    t.to_csv(target, index=False, float_format='%.5g')
    cur = box[box.season == a.year]
    five = float((cur.groupby(['game_id', 'team_id']).starter.sum() == 5).mean())
    print(a.year, len(t), '行', t.shape[1], '欄', t.game_id.nunique(), '場', t.date.min(), t.date.max(), f'；啱啱 5 個正選嘅隊場 {five:.1%}', flush=True)
    for c in checks:
        print(f'　得分核對 {c["season"]} 季：核咗 {c["checked"]}／{c["games"]} 場，對唔到 {c["bad"]} 場（成場唔入歷史）', flush=True)
    if five < .95:
        print('⚠️ 正選欄唔齊（< 95% 隊場有 5 個正選）：B／K 組呢季唔可信，要喺實驗記錄寫低', flush=True)


if __name__ == '__main__':
    main()
