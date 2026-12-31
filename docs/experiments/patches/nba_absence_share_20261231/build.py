"""EXP-20261231-01：隊友缺陣新欄。
  主判 L ＝「21:00 名單版預計空出份額」（第二版，12-31 改版）；消融 L1（只分鐘＋組別）、L2（上一場缺陣、F/C 合組，冇名單）；
  UB 上限版（今場真缺陣，只報）；V／W／N／S（第一版四臂，功效 0% 唔開，只留喺 absence.csv 做記錄，唔上載）。
冇賠率、冇讓分。同 EXP-20261224-47 build.py 一樣嘅行篩法；同日賽事全部計完先入歷史。

用法：
  build.py <hoopR 資料夾> <輸出資料夾> <季完結年> [--keys <feat.<年>.csv>] [--merge <舊表資料夾>] [--leak-check YYYY-MM-DD]
           [--real-list <csv>]
  輸出 <輸出>/absence.<年>.csv（game_id,date,player_id,team_id＋全部新欄）。
  --keys  ：只計呢份舊特徵表嘅 (game_id, player_id)，而且要一行唔少（同新底訓練表逐行對齊）。
  --merge ：另寫 <輸出>/table/feat.<年>.csv（舊欄＋MERGE_COLS）同抄 label.<年>.csv，之後直接用 EXP-47 pack.py 打包。
  --leak-check：將嗰日及之後嘅數據亂改（嗰日之後再隨機剷走兩成行）再計一次，嗰日或之前每一格都要一樣，唔一樣就拋錯。
  --real-list：只准 2027 季。用真 21:00 名單（欄 date_us、team_id 或 team（hoopR 縮寫）、athlete_id、status21 ∈ Out/DTD/none；
               export_list_2100.py 出）代替模擬名單，砌同一批 L 欄（同一個函數 listed()）。冇名單嘅 (美國日, 球隊) 成場剔走，
               --keys 只對有名單嗰批行要求一行唔少。

時點（見預先登記「時點」一節）：
  L（主判）＝每個主力隊友 P(今場缺陣｜上一場有冇打, 21:00 名單狀態) × 平時數據；名單狀態訓練／測試用模擬（見 draw_status），
           2026-27 盈利尺用真名單。模擬用咗今場真相，見記錄「模擬名單」一節。
  L2、V、W、N＝隊友喺「球隊上一場」冇上陣，就當今場缺陣；完全唔睇今場名單。
  UB（只報）＝隊友今場真係冇上陣（賽後先知，有洩漏）。
"""
from __future__ import annotations

import argparse
import hashlib
import random
import shutil
import sys
from collections import defaultdict
from pathlib import Path

REN = dict(minutes='MIN', points='PTS', rebounds='REB', assists='AST', three_point_field_goals_made='FG3M', field_goals_attempted='FGA',
           three_point_field_goals_attempted='FG3A', free_throws_attempted='FTA', field_goals_made='FGM', free_throws_made='FTM',
           offensive_rebounds='OREB', defensive_rebounds='DREB', turnovers='TOV', steals='STL', blocks='BLK', fouls='PF')
POS = {'PG': 'G', 'SG': 'G', 'G': 'G', 'GF': 'F', 'SF': 'F', 'PF': 'F', 'F': 'F', 'FC': 'C', 'C': 'C'}
BOX = ('MIN', 'PTS', 'REB', 'OREB', 'DREB', 'AST', 'FG3M', 'FG3A', 'FGA', 'FTA', 'TOV', 'LOAD')
KEY = dict(pts='PTS', reb='REB', oreb='OREB', dreb='DREB', ast='AST', fg3a='FG3A', fg3m='FG3M', load='LOAD')

# 預先登記嘅常數（改任何一個 = 新實驗）
WINDOW, REG_MIN, REG_APPS = 10, 12.0, 3          # 主力 = 球隊最近 10 場入面上過 ≥3 場、上陣嗰幾場平均 ≥12 分鐘
SHRINK_W, CAP_N = 5.0, 30                        # W 收縮 n/(n+5)；場數類欄封頂 30
HOT_N, HOT_PRIOR, HOT_SHRINK = 3, 40, 5.0        # S：最近 3 場對再之前 40 場；每場率加 5 分鐘先驗
BUCKETS = (('n1', 1, 1), ('n2', 2, 5), ('n6', 6, 10 ** 9))

SHARE = ('pts', 'reb', 'oreb', 'dreb', 'ast', 'fg3a', 'load')
N_STATS = ('pts', 'reb', 'ast', 'load')
WO_STATS = ('pts', 'reb', 'ast', 'fg3m')
HOT_STATS = ('pts', 'reb', 'ast', 'fg3m')
UB_NEW = ('pts', 'reb', 'ast', 'load')

V_COLS = [f'z_usage_vac_{s}' for s in SHARE] + [f'z_usage_vacpos_{s}' for s in SHARE] + ['z_minutes_vacn', 'z_minutes_vac12']
W_COLS = [f'z_rate_wo_{s}' for s in WO_STATS] + ['z_minutes_wo', 'z_minutes_won']
N_COLS = [f'z_usage_vac{b}_{s}' for b, _, _ in BUCKETS for s in N_STATS] + ['z_minutes_vacstreak']
S_COLS = [f'z_rate_hot_{s}' for s in HOT_STATS] + [f'z_rate_cold_{s}' for s in HOT_STATS]
UB_COLS = [f'z_usage_vacub_{s}' for s in SHARE] + ['z_minutes_vacubn', 'z_minutes_vacub12'] + [f'z_usage_vacubnew_{s}' for s in UB_NEW]

# ── 第二版（12-31 改版）：21:00 名單版 ───────────────────────────────
# known_list_2100.py 實量（正式 21:00 封存快照，434 場，美國日 2026-11-04 至 12-07；隊友近十場平均 ≥12 分鐘、至少 3 場）。
# (上一場缺陣?, 名單狀態) → (今場缺陣人數, 今場上陣人數)。改任何一格 = 新實驗。
LIST_TABLE = {(True, 'Out'): (308, 44), (True, 'DTD'): (36, 62), (True, 'none'): (99, 151),
              (False, 'Out'): (44, 1), (False, 'DTD'): (56, 82), (False, 'none'): (199, 3626)}
STATUSES = ('Out', 'DTD', 'none')
P_OUT = {k: o / (o + p) for k, (o, p) in LIST_TABLE.items()}        # P(今場缺陣｜上一場, 名單)
LIST_SEED = 20261231
GROUP = {'G': 'sml', 'F': 'big', 'C': 'big'}                         # F/C 合做大個（修正 vacpos 只認完全相同位置）
DELTA_STATS = ('pts', 'reb', 'ast', 'load')

L1_COLS = ['z_minutes_lvacn', 'z_minutes_lvac', 'z_minutes_lvacbig', 'z_minutes_lvacsml', 'z_minutes_lvacgrp']
L_COLS = (L1_COLS + [f'z_usage_lvac_{s}' for s in SHARE] + [f'z_usage_lvacgrp_{s}' for s in SHARE]
          + ['z_minutes_ldelta', 'z_minutes_ldeltagrp'] + [f'z_usage_ldelta_{s}' for s in DELTA_STATS])
L2_COLS = ['z_minutes_gvacn', 'z_minutes_gvac', 'z_minutes_gvacbig', 'z_minutes_gvacsml', 'z_minutes_gvacgrp']

ALL_COLS = V_COLS + W_COLS + N_COLS + S_COLS + UB_COLS + L_COLS + L2_COLS
MERGE_COLS = L_COLS + L2_COLS + UB_COLS             # 只有呢批上載（L1 ⊂ L）；V／W／N／S 唔開，唔上載，留多啲早期季份
INT_COLS = {'z_minutes_vacn', 'z_minutes_won', 'z_minutes_vacstreak', 'z_minutes_vacubn', 'z_minutes_gvacn'}
GUARD = r'z_(?:rate|minutes|usage)_[a-z0-9_]+'      # colab_queue NBA 欄名守門（呢度用嘅三個因素組）


def p_status(truth_out, last_out):
    """模擬用：P(名單狀態｜今場真相, 上一場狀態)，由 LIST_TABLE 同一欄（今場缺陣或者上陣）按行比例。"""
    j = 0 if truth_out else 1
    n = {s: LIST_TABLE[bool(last_out), s][j] for s in STATUSES}
    tot = sum(n.values())
    return {s: v / tot for s, v in n.items()}


def draw_status(game_id, athlete_id, truth_out, last_out):
    """模擬 21:00 名單狀態：固定種子＋(game_id, athlete_id) 雜湊 → 均勻數 → 按 p_status 揀。
    同一球員同一場永遠同一個狀態（唔理係邊個隊友嗰行、唔理行次序）；唔同球員／場次之間當獨立（限制見記錄）。"""
    h = hashlib.sha256(f'{LIST_SEED}|{int(game_id)}|{int(athlete_id)}'.encode()).digest()
    u = int.from_bytes(h[:8], 'big') / 2 ** 64
    acc = 0.
    for s, p in p_status(truth_out, last_out).items():
        acc += p
        if u < acc:
            return s
    return STATUSES[-1]


def clip(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class Builder:
    """逐日餵 box。features() 只睇已經 add_day() 嘅日子（即係今日之前）；UB 同 L（模擬名單）先睇今場上陣名單。
    real = {(美國日, team_id): {athlete_id: 'Out'/'DTD'/'none'}}：真 21:00 名單；有就唔模擬，冇名單嘅場 features() 回 None。"""

    def __init__(self, real=None):
        self.team_games = defaultdict(list)    # (team, season) -> [dict(gid, date, box={pid: {stat: v}})]，時間順
        self.logs = defaultdict(list)          # pid -> [dict(date, season, team, pos, **stats)]
        self.last_day = ''
        self._cache = {}
        self.real = real

    def add_day(self, rows):
        if not rows:
            return
        day = rows[0]['date']
        if any(r['date'] != day for r in rows) or day <= self.last_day:
            raise ValueError('add_day 要一日一次、日子遞增')
        games = defaultdict(dict)
        for r in rows:
            games[r['team_id'], r['season'], r['game_id']][r['athlete_id']] = {k: float(r[k]) for k in BOX}
        for (team, season, gid), box in sorted(games.items(), key=lambda kv: (str(kv[0][2]), str(kv[0][0]))):
            self.team_games[team, season].append(dict(gid=gid, date=day, box=box))
        for r in sorted(rows, key=lambda r: (str(r['game_id']), str(r['athlete_id']))):
            self.logs[r['athlete_id']].append(dict(date=day, season=r['season'], team=r['team_id'], pos=r['pos'], **{k: float(r[k]) for k in BOX}))
        self.last_day = day

    # ── 主力同缺陣 ──────────────────────────────────────────────
    def regulars(self, team, season, pid):
        """主力 = 本季幫呢隊最近 10 次上陣（最少 3 次）平均 ≥12 分鐘，而且之後冇幫第二隊打過。
        用佢自己嘅上陣場（唔係球隊最近 10 場），所以長期傷缺嘅人唔會因為「最近冇打」而跌出主力。
        每人每場數據 = 嗰幾次上陣平均；球隊分母 = 球隊最近 10 場每場合計平均。"""
        games = self.team_games.get((team, season), [])
        key = (team, season, len(games), self.last_day)    # 同一日之內先共用（轉會資料每日都可能變）
        if key not in self._cache:
            apps = defaultdict(list)
            for g in games:
                for a, st in g['box'].items():
                    apps[a].append(st)
            reg = {}
            for a, xs in apps.items():
                xs = xs[-WINDOW:]
                if len(xs) < REG_APPS or sum(x['MIN'] for x in xs) / len(xs) < REG_MIN:
                    continue
                if self.logs[a][-1]['team'] != team:       # 之後已經幫第二隊上過陣 = 轉咗會，唔算缺陣
                    continue
                reg[a] = {k: sum(x[k] for x in xs) / len(xs) for k in BOX}
            recent = games[-WINDOW:]
            tot = {k: sum(sum(st[k] for st in g['box'].values()) for g in recent) / len(recent) for k in BOX} if recent else {}
            self._cache = {key: (reg, tot)}                # 只留最新一個：同一隊同一日嘅球員共用
        reg, tot = self._cache[key]
        return {a: v for a, v in reg.items() if a != pid}, tot

    @staticmethod
    def streak(games_all, a):
        n = 0
        for g in reversed(games_all):
            if a in g['box']:
                break
            n += 1
        return n

    @staticmethod
    def share(group, tot, s):
        k = KEY[s]
        return sum(v[k] for v in group.values()) / tot[k] if tot.get(k, 0) > 0 else 0.0

    def pos(self, a):
        return self.logs[a][-1]['pos']

    # ── W：缺陣嗰批主力全部唔喺度嘅過往場次 ─────────────────────
    def split(self, pid, cons, games_all):
        out = {c: 0.0 for c in W_COLS}
        out['z_minutes_won'] = 0
        if not cons:
            return out
        first = {a: next(i for i, g in enumerate(games_all) if a in g['box']) for a in cons}
        start = max(first.values())                    # 全部人都已經喺隊之後先算（「有」同「冇」兩組都係）
        wo, w = [], []
        for i, g in enumerate(games_all):
            st = g['box'].get(pid)
            if st is None or i < start:                # 加盟前嘅場兩組都唔入（覆核甲 1）
                continue
            (wo if all(a not in g['box'] for a in cons) else w).append(st)
        n = len(wo)
        out['z_minutes_won'] = min(n, CAP_N)
        if not n or not w:
            return out
        k = n / (n + SHRINK_W)
        mw, mo = sum(x['MIN'] for x in w), sum(x['MIN'] for x in wo)
        if mw > 0 and mo > 0:
            for s in WO_STATS:
                K = KEY[s]
                out[f'z_rate_wo_{s}'] = k * (sum(x[K] for x in wo) / mo - sum(x[K] for x in w) / mw)
        out['z_minutes_wo'] = k * (mo / n - mw / len(w))
        return out

    # ── S：近 3 場每分鐘產出連續高過／低過自己長期水平 ───────────
    def hot(self, pid):
        out = {c: 0.0 for c in S_COLS}
        log = self.logs.get(pid, [])
        if len(log) < HOT_N + 5:
            return out
        recent, prior = log[-HOT_N:], log[-HOT_N - HOT_PRIOR:-HOT_N]
        minutes = sum(x['MIN'] for x in prior)
        if minutes <= 0:
            return out
        for s in HOT_STATS:
            K = KEY[s]
            base = max(sum(x[K] for x in prior) / minutes, 1e-3)       # 長期每分鐘產出；下限防除零（例：中鋒三分）
            rel = [((x[K] + HOT_SHRINK * base) / (x['MIN'] + HOT_SHRINK)) / base - 1 for x in recent]
            out[f'z_rate_hot_{s}'], out[f'z_rate_cold_{s}'] = clip(min(rel), -1, 3), clip(max(rel), -1, 3)
        return out

    # ── L／L1：21:00 名單版預計空出份額（模擬名單同真名單都行 listed()）──────
    def statuses(self, r, reg, last, today_team):
        """每個主力隊友嘅 21:00 名單狀態。真名單：查 self.real（冇列 = none）；模擬：draw_status（要今場上陣名單）。"""
        if self.real is not None:
            got = self.real[r['date'], r['team_id']]
            return {a: got.get(a, 'none') for a in reg}
        return {a: draw_status(r['game_id'], a, a not in today_team, a not in last) for a in reg}

    def listed(self, reg, tot, last, status, mypos):
        """Σ P(今場缺陣｜上一場, 名單) × 平時數據；變化項 = Σ (P − 上一場缺陣) × 平時數據（返嚟嘅隊友 < 0）。"""
        p = {a: P_OUT[a not in last, status[a]] for a in reg}
        d = {a: p[a] - float(a not in last) for a in reg}
        grp = GROUP[mypos]

        def tot_of(w, k, sub=None):
            return sum(w[a] * v[k] for a, v in reg.items() if sub is None or GROUP[self.pos(a)] == sub)

        def share(w, s, sub=None):
            k = KEY[s]
            return tot_of(w, k, sub) / tot[k] if tot.get(k, 0) > 0 else 0.0
        f = dict(z_minutes_lvacn=sum(p.values()), z_minutes_lvac=tot_of(p, 'MIN'), z_minutes_lvacbig=tot_of(p, 'MIN', 'big'),
                 z_minutes_lvacsml=tot_of(p, 'MIN', 'sml'), z_minutes_lvacgrp=tot_of(p, 'MIN', grp),
                 z_minutes_ldelta=tot_of(d, 'MIN'), z_minutes_ldeltagrp=tot_of(d, 'MIN', grp))
        for s in SHARE:
            f[f'z_usage_lvac_{s}'], f[f'z_usage_lvacgrp_{s}'] = share(p, s), share(p, s, grp)
        for s in DELTA_STATS:
            f[f'z_usage_ldelta_{s}'] = share(d, s)
        return f

    def gone(self, reg, last, mypos):
        """L2：上一場缺陣（同 V 一樣嘅時點），只係位置改 F/C 合組；冇名單。"""
        g = {a: v for a, v in reg.items() if a not in last}
        grp = GROUP[mypos]
        m = lambda sub: sum(v['MIN'] for a, v in g.items() if sub is None or GROUP[self.pos(a)] == sub)  # noqa: E731
        return dict(z_minutes_gvacn=len(g), z_minutes_gvac=m(None), z_minutes_gvacbig=m('big'), z_minutes_gvacsml=m('sml'),
                    z_minutes_gvacgrp=m(grp))

    def features(self, r, today_team=None):
        """r = 今場一行（用 game_id、date、athlete_id、team_id、season、pos）；today_team = 今場同隊上陣名單（UB 同模擬名單用）。
        真名單模式下嗰場冇名單就回 None（唔准靜靜雞退返模擬）。"""
        pid, team, season = r['athlete_id'], r['team_id'], r['season']
        if self.real is not None and (r['date'], team) not in self.real:
            return None
        if self.real is None and today_team is None:
            raise ValueError('模擬名單要今場上陣名單')
        f = {c: (0 if c in INT_COLS else 0.0) for c in ALL_COLS}
        f.update(self.hot(pid))
        games_all = self.team_games.get((team, season), [])
        if not games_all:
            return f
        reg, tot = self.regulars(team, season, pid)
        last = games_all[-1]['box']
        f.update(self.listed(reg, tot, last, self.statuses(r, reg, last, today_team), r['pos']))
        f.update(self.gone(reg, last, r['pos']))
        cons = {a: v for a, v in reg.items() if a not in last}
        same = {a: v for a, v in cons.items() if self.pos(a) == r['pos']}
        for s in SHARE:
            f[f'z_usage_vac_{s}'], f[f'z_usage_vacpos_{s}'] = self.share(cons, tot, s), self.share(same, tot, s)
        f['z_minutes_vacn'], f['z_minutes_vac12'] = len(cons), sum(v['MIN'] for v in cons.values())
        streaks = {a: self.streak(games_all, a) for a in cons}
        for b, lo, hi in BUCKETS:
            sub = {a: v for a, v in cons.items() if lo <= streaks[a] <= hi}
            for s in N_STATS:
                f[f'z_usage_vac{b}_{s}'] = self.share(sub, tot, s)
        if cons:
            top = max(cons, key=lambda a: (cons[a]['MIN'], str(a)))
            f['z_minutes_vacstreak'] = min(streaks[top], CAP_N)
        f.update(self.split(pid, cons, games_all))
        if today_team is not None:
            ub = {a: v for a, v in reg.items() if a not in today_team}
            new = {a: v for a, v in ub.items() if a in last}
            for s in SHARE:
                f[f'z_usage_vacub_{s}'] = self.share(ub, tot, s)
            for s in UB_NEW:
                f[f'z_usage_vacubnew_{s}'] = self.share(new, tot, s)
            f['z_minutes_vacubn'], f['z_minutes_vacub12'] = len(ub), sum(v['MIN'] for v in ub.values())
        return f


def run(days, year, keys=None, real=None):
    """days: [(date, [row…])]（日子遞增）。回傳 year 季每行新欄；keys = {(game_id, player_id)} 就只計呢批。
    real = 真 21:00 名單（見 Builder）；冇名單嘅場唔出行。"""
    b, out = Builder(real), []
    for day, rows in days:
        if any(r['season'] == year for r in rows):
            team = defaultdict(set)
            for r in rows:
                team[r['game_id'], r['team_id']].add(r['athlete_id'])
            for r in rows:
                if r['season'] != year or (keys is not None and (r['game_id'], r['athlete_id']) not in keys):
                    continue
                f = b.features(r, team[r['game_id'], r['team_id']])
                if f is not None:
                    out.append(dict(game_id=r['game_id'], date=day, player_id=r['athlete_id'], team_id=r['team_id'], **f))
        b.add_day(rows)
    return out


def read_list(path, src, year):
    """真 21:00 名單 csv → {(美國日, team_id): {athlete_id: 狀態}}。欄 date_us、team_id 或 team（hoopR 縮寫）、athlete_id、status21。"""
    import pandas as pd
    t = pd.read_csv(path, dtype=str)
    if not {'date_us', 'athlete_id', 'status21'} <= set(t) or not ({'team_id', 'team'} & set(t)):
        raise SystemExit('名單 csv 欄唔齊：要 date_us、team_id 或 team、athlete_id、status21')
    if t[['date_us', 'athlete_id', 'status21']].isna().any().any() or not t.status21.isin(STATUSES).all():
        raise SystemExit(f'名單 csv 有缺值或者狀態唔係 {STATUSES}')
    if 'team_id' in t and t.team_id.notna().all():
        t['tid'] = t.team_id.astype(int)
    else:
        box = pd.read_parquet(src / f'player/player_box_{year}.parquet', columns=['team_id', 'team_abbreviation']).drop_duplicates()
        if box.team_abbreviation.duplicated().any():
            raise SystemExit('hoopR 縮寫對多過一隊')
        abbr = dict(zip(box.team_abbreviation, box.team_id.astype(int)))
        if not t.team.isin(abbr).all():
            raise SystemExit(f'對唔到縮寫：{sorted(set(t.team) - set(abbr))[:5]}')
        t['tid'] = t.team.map(abbr)
    t['aid'] = t.athlete_id.astype(int)
    if t.duplicated(['date_us', 'tid', 'aid']).any():
        raise SystemExit('名單 csv 同一日同一隊同一球員多過一行')
    real = defaultdict(dict)
    for d, tid, aid, s in zip(t.date_us, t.tid, t.aid, t.status21):
        real[str(d)[:10], int(tid)][int(aid)] = s
    return dict(real)


# ── 讀 hoopR（同 EXP-47 build.py load() 一樣嘅篩法）──────────────
def load(src, y, year):
    import pandas as pd
    p = pd.read_parquet(src / f'player/player_box_{y}.parquet').rename(columns=REN)
    p = p[(p.MIN.fillna(0) > 0) & p.season_type.isin([2, 3])].copy()
    p['date'], p['season'] = p.game_date.astype(str), y
    size = p.groupby('team_id').game_id.nunique()
    need = 8 if y == 2027 else 40
    p = p[p.team_id.isin(size.index[size >= need]) & p.opponent_team_id.isin(size.index[size >= need])]
    num = [c for c in REN.values() if c in p]
    p[num] = p[num].fillna(0).astype(float)
    p['pos'] = p.athlete_position_abbreviation.map(POS).fillna('F')
    p['LOAD'] = p.FGA + .44 * p.FTA + p.TOV
    p = p[['game_id', 'season', 'date', 'athlete_id', 'team_id', 'pos', *BOX]].drop_duplicates(['game_id', 'athlete_id'])
    p = p[p.groupby('game_id').team_id.transform('nunique') == 2]
    p['game_id'], p['athlete_id'], p['team_id'] = p.game_id.astype(int), p.athlete_id.astype(int), p.team_id.astype(int)
    return p


def to_days(frame):
    frame = frame.sort_values(['date', 'game_id', 'team_id', 'athlete_id'], kind='stable')
    return [(d, g.to_dict('records')) for d, g in frame.groupby('date', sort=True)]


def scramble(frame, start, seed=20261231):
    """嗰日及之後：數據欄隨機打亂；嗰日之後：再隨機剷走兩成行。嗰日嘅上陣名單唔郁（UB 本來就睇今場名單）。"""
    rng = random.Random(seed)
    f = frame.copy()
    late = f.date >= start
    for k in BOX:
        v = f.loc[late, k].tolist()
        rng.shuffle(v)
        f.loc[late, k] = v
    after = f.index[f.date > start].tolist()
    return f.drop(rng.sample(after, len(after) // 5))


def main(argv=None):
    import pandas as pd
    ap = argparse.ArgumentParser()
    ap.add_argument('src', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('year', type=int)
    ap.add_argument('--keys', type=Path)
    ap.add_argument('--merge', type=Path)
    ap.add_argument('--leak-check')
    ap.add_argument('--real-list', type=Path)
    a = ap.parse_args(argv)
    if a.year > 2027:
        raise SystemExit('季份唔啱')
    if a.real_list and a.year != 2027:
        raise SystemExit('--real-list 只准 2027 季（歷史冇 21:00 名單，訓練季一定用模擬）')
    if a.year == 2027 and not a.real_list and not a.leak_check:
        raise SystemExit('2027 季一定要用真 21:00 名單（--real-list），唔准模擬')
    real = read_list(a.real_list, a.src, a.year) if a.real_list else None
    frame = pd.concat([load(a.src, y, a.year) for y in (a.year - 1, a.year) if y >= 2002], ignore_index=True)
    old = pd.read_csv(a.keys) if a.keys else None
    if old is not None and real is not None:
        cov = [(str(d), int(t)) in real for d, t in zip(old.date, old.team_id)]
        print(f'真名單：舊表 {len(old)} 行，有 21:00 名單 {sum(cov)} 行；冇名單嘅 {len(old) - sum(cov)} 行剔走（所有臂一樣）', flush=True)
        old = old[cov].reset_index(drop=True)
    keys = set(zip(old.game_id.astype(int), old.player_id.astype(int))) if old is not None else None
    rows = pd.DataFrame(run(to_days(frame), a.year, keys, real))
    if rows.empty:
        raise SystemExit('冇行')
    if old is not None:
        got = rows.merge(old[['game_id', 'player_id', 'date', 'team_id']], on=['game_id', 'player_id'], how='right', validate='1:1', suffixes=('', '_old'), indicator=True)
        if (got._merge != 'both').any() or (got.date != got.date_old).any() or (got.team_id != got.team_id_old).any():
            raise SystemExit(f'同舊表對唔齊：缺 {(got._merge != "both").sum()} 行')
    if rows.isna().any().any():
        raise SystemExit('有缺值')
    if a.leak_check:
        again = pd.DataFrame(run(to_days(scramble(frame, a.leak_check)), a.year, keys, real))
        k = ['game_id', 'player_id']
        x = rows[rows.date <= a.leak_check].sort_values(k).reset_index(drop=True)
        y = again[again.date <= a.leak_check].sort_values(k).reset_index(drop=True)
        if len(x) != len(y) or not x.equals(y):
            raise SystemExit(f'洩漏測試唔過：{a.leak_check} 或之前有格變咗')
        print(f'洩漏測試過：{a.leak_check} 或之前 {len(x)} 行、{len(ALL_COLS)} 個新欄一格都冇變（之後亂改、剷兩成行）')
    a.out.mkdir(parents=True, exist_ok=True)
    rows.to_csv(a.out / f'absence.{a.year}.csv', index=False, float_format='%.5g')
    print(a.year, len(rows), '行', rows.date.min(), rows.date.max(), '名單', '真' if real is not None else '模擬',
          '上一場有主力缺陣', round(float((rows.z_minutes_gvacn > 0).mean()), 3), '今場（UB）', round(float((rows.z_minutes_vacubn > 0).mean()), 3),
          'L 預計缺陣人數平均', round(float(rows.z_minutes_lvacn.mean()), 3), 'L 變化項 <0 比例', round(float((rows.z_minutes_ldelta < 0).mean()), 3), flush=True)
    if a.merge:
        if old is None:
            raise SystemExit('--merge 要配 --keys')
        feat = pd.read_csv(a.merge / f'feat.{a.year}.csv')
        if set(ALL_COLS) & set(feat):
            raise SystemExit('舊表已經有新欄名')
        if real is not None:
            feat = feat[[k in keys for k in zip(feat.game_id.astype(int), feat.player_id.astype(int))]].reset_index(drop=True)
        both = feat.merge(rows[['game_id', 'player_id', *MERGE_COLS]], on=['game_id', 'player_id'], how='left', validate='1:1')
        if len(both) != len(feat) or len(both) != len(rows) or both[MERGE_COLS].isna().any().any():
            raise SystemExit('合併後行數或者新欄唔齊')
        (a.out / 'table').mkdir(exist_ok=True)
        both.to_csv(a.out / 'table' / f'feat.{a.year}.csv', index=False, float_format='%.5g')
        label = a.merge / f'label.{a.year}.csv'
        if label.exists():
            if real is None:
                shutil.copyfile(label, a.out / 'table' / label.name)
            else:                                      # 真名單版剔咗行：答案檔跟住剔，唔好同特徵表行數唔一
                lab = pd.read_csv(label)
                lab[[k in keys for k in zip(lab.game_id.astype(int), lab.player_id.astype(int))]].to_csv(a.out / 'table' / label.name, index=False)
        print('合併：', both.shape, '→', a.out / 'table')


if __name__ == '__main__':
    main(sys.argv[1:])
