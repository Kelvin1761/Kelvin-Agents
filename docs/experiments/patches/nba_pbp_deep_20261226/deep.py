"""NBA 逐球深入：三張公開表（逐球、球員、球隊）→ 場次核對表 → 只用 ok 場砌每個球員每場一行＋每對隊友每場一行（賽後數，只准用嚟計之後日子嘅特徵）。
deep.py <公開檔資料夾> <輸出夾> <季>          寫 games.<季>.csv、shot.<季>.parquet；唔係第一季（2011）再寫 deep.<季>.parquet、pair.<季>.parquet
                                              （期望表讀上一季 ok 場嘅 shot.<季-1>.parquet，所以要由 2011 順住跑）
deep.py --quality <公開檔資料夾> <季> [<季>…]  逐季報出手距離缺值同壞值
run() 係唯一入口：每季只行一次，上一季聯盟期望表用返佢自己行 run() 留低嘅 ok 場出手。三張表用場次 ID 聯集，每場一行 ok／excluded 同原因；
單場出事只剔嗰場，常規賽剔場多過 3% 先成季停。個人出手、命中以官方 box score 為準，逐球只提供位置、時間同配搭；
「三分入面接球比例」分子分母都用逐球（同一套三分認法），唔會一邊官方一邊逐球。
由 EXP-20261225-01 嘅 pbp.py 改成；唔讀任何讓分／賠率欄。"""
import sys
import hashlib, json, fcntl
from contextlib import contextmanager
from collections import defaultdict
from pathlib import Path
import numpy as np, pandas as pd

BANNED = {'game_spread', 'home_team_spread', 'home_favorite', 'game_spread_available'}
HOLDOUT, LAST = ('2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'), '2026-11-30'       # 四日同 LAST 之後都唔准入表（同 dev_inventory 一樣，有測試核對）
FLAGS = ['is_field_goal', 'is_made_shot', 'is_free_throw', 'is_substitution', 'is_technical', 'is_pullup', 'is_step_back', 'is_fadeaway', 'is_turnaround',
         'is_driving', 'is_floater', 'is_running', 'is_cutting', 'is_putback', 'is_tip', 'is_blocked', 'is_and_one', 'is_end_period_heave',
         'is_rebound', 'is_offensive_rebound', 'is_deadball_rebound', 'is_transition', 'is_garbage_time']
PB_KEY = ('ng', 'cl', 'first', 'stints', 'dch', 'och', 'dr', 'or_', 'tmm', 'tma', 'rim', 'mid', 'three', 'asd', 'trans', 'putb')   # 舊 23 欄 _pb_ 額外原始累計（同 ok 場一次過重砌）
IDS = ['team_id', 'athlete_id_1', 'athlete_id_2', 'sub_in_player_id', 'sub_out_player_id', 'shooter_player_id', 'assist_player_id', 'rebound_player_id', 'turnover_player_id', 'foul_player_id']
COLS = ['game_id', 'game_date', 'season_type', 'game_play_number', 'period', 'start_quarter_seconds_remaining', 'home_score', 'away_score', 'shot_distance', 'coordinate_y',
        'shot_family', 'score_value', 'ft_number', 'ft_trip_kind', 'foul_class', 'text', 'type_text', *FLAGS, *IDS]
OPTIONAL = {'is_end_period_heave'}                           # 舊季冇呢欄就當冇超遠投；對唔上官方嘅場照剔，唔會靜靜計錯
OFFICIAL = ['field_goals_attempted', 'field_goals_made', 'three_point_field_goals_attempted', 'three_point_field_goals_made']
BOX = ['game_id', 'season_type', 'athlete_id', 'athlete_display_name', 'team_id', 'starter', 'minutes', 'home_away', 'game_date', 'athlete_position_abbreviation', *OFFICIAL]
TEAM = ['game_id', 'season_type', 'team_id', 'game_date']
assert not BANNED & {*COLS, *BOX, *TEAM}
PERSONAL = {'shooting', 'shooting_block', 'personal', 'blocking', 'offensive', 'charge', 'loose_ball', 'take', 'transition_take', 'flagrant_1', 'flagrant_2',
            'away_from_play', 'inbound', 'clear_path', 'double_personal'}                      # 技術犯規唔計落個人犯規
CLUBS = 30                                                   # 正式球隊編號 1–30；其餘係全明星／新秀表演賽
REGULAR, PLAYOFF, PLAYIN = 2, 3, 5                           # ESPN season_type：常規賽、季後賽、附加賽
CAP = .03                                                    # 每季常規賽剔場上限
NONREG = {'附加賽', '非常規賽', '表演賽'}                      # 呢啲原因唔計入常規賽剔場率（缺表、缺值照計）
MINGAP = 12                                                  # 重砌分鐘同官方差多過一節 = 節內事件遺失或者身份錯，剔場
FIRST = 2011                                                 # 最早一季：只做下一季期望表，冇上一季可比
SHOT = ['game_id', 'game_date', 'season', 'who', 'three', 'bin', 'kind', 'pts']
BIG, QUICK = 15, 30                                          # 大比數分差；犯規後幾多秒內被換出先當「因犯規離場」
KEY = ('min', 'q1', 'q2', 'q3', 'q4', 'up', 'dn', 'fo', 'pf', 'fga', 'made', 'blk', 'a1', 'fd', 'ast', 'load', 'tload')
POS = dict(PG='G', SG='G', G='G', SF='F', PF='F', F='F', GF='F', FC='C', C='C')      # 同底表 build.py 一樣（有測試核對）；唔知位置 = 缺


class Bad(ValueError):
    """單場異常：只剔嗰場同記原因，唔中止成季。其他錯誤（程式錯）照樣中止。"""
    def __init__(self, reason, detail=''):
        super().__init__(f'{reason}：{detail}')
        self.reason, self.detail = reason, str(detail)


def allowed(dates):
    d = pd.to_datetime(dates, errors='coerce').dt.normalize()
    return ~d.isin(pd.to_datetime(list(HOLDOUT))) & (d <= pd.Timestamp(LAST))


def read(path, cols):
    import pyarrow.parquet as pq
    have = set(pq.read_schema(path).names)
    d = pd.read_parquet(path, columns=[c for c in cols if c in have or c not in OPTIONAL])
    return d.assign(**{c: False for c in OPTIONAL & (set(cols) - have)})


def clean(d):
    d = d[allowed(d.game_date) | pd.to_datetime(d.game_date, errors='coerce').isna()].copy()  # 壞日期留畀單場核對
    d[FLAGS] = d[FLAGS].astype('boolean').fillna(False).astype(bool)
    d[IDS] = d[IDS].fillna(0).astype('int64')
    return d


def oncourt_evidence(x):
    """後備席技犯同逐離場唔代表該球員當時喺場。"""
    return not (str(x.get('type_text', '')).strip().lower() == 'ejection' or
                (x['is_technical'] and not (x['is_free_throw'] or x['is_field_goal'] or x['is_substitution'])))


def tables(src, y):
    """讀三張表；任何一張表有一行落喺禁日，成場三張表喺呢度先去走（唔准入任何表，包括核對表）。"""
    src = Path(src)
    x = [read(src / f'pbp/play_by_play_{y}.parquet', COLS), read(src / f'player/player_box_{y}.parquet', BOX), read(src / f'team/team_box_{y}.parquet', TEAM)]
    if any(d.game_id.isna().any() for d in x):
        raise ValueError('來源缺 game_id，無法歸場')
    ban = pd.concat([d.game_id[pd.to_datetime(d.game_date, errors='coerce').notna() & ~allowed(d.game_date)] for d in x])
    p, b, c = (d[~d.game_id.isin(ban)] for d in x)
    return clean(p), b, c


def shots(d):
    """每次出手：係咪三分、點樣出手、距離格。壞距離（缺值、負數、長過場、「0 呎跳投」）自成一格，唔估。
    三分：射入有得分做準；射失好多只寫「27-foot step back jumpshot」，所以要用距離同底角位置補認，唔係射失三分會當咗中距離。"""
    f = d[d.is_field_goal].copy()
    f['who'] = f.shooter_player_id.where(f.shooter_player_id != 0, f.athlete_id_1)
    text = f.text.fillna('')
    dist = f.shot_distance.where(f.shot_distance.between(0, 94))
    f['bad'] = dist.isna() | ((dist == 0) & (f.shot_family == 'jump_shot'))
    far = (dist >= 24) | ((dist >= 22) & f.coordinate_y.abs().between(22, 25))                 # 座標壞值（正負 2 億）過唔到 between
    says3 = (f.score_value == 3) | (~f.is_made_shot & text.str.contains('three point|3-pt|3pt', case=False))
    says2 = ~says3 & (f.is_made_shot | text.str.contains('two point', case=False))
    f['three'] = says3 | (~says2 & far & ~f.get('_explicit_three', pd.Series(False, index=f.index)))
    f['kind'] = np.select([f.is_putback | f.is_tip | (f.shot_family == 'tip'), f.is_pullup | f.is_step_back | f.is_fadeaway | f.is_turnaround,
                           f.is_driving | f.is_floater | f.is_running | f.is_cutting], ['putback', 'pullup', 'drive'], 'catch')
    bin2, bin3 = np.searchsorted([4, 10, 16], dist, side='right'), np.searchsorted([24, 27, 30], dist, side='right')
    f['bin'] = np.where(f.bad, -1, np.where(f.three, bin3, bin2))
    f['pts'] = np.where(f.is_made_shot, np.where(f.three, 3., 2.), 0.)
    return f


def league_table(prev, k=200):
    """上一季聯盟：每格平均每次出手得分，細格收縮去同距離，再收縮去二分／三分整體。"""
    top = prev.groupby('three').pts.mean()
    mid = prev.groupby(['three', 'bin']).pts.agg(['sum', 'size'])
    mid = (mid['sum'] + k * mid.index.get_level_values(0).map(top)) / (mid['size'] + k)
    c = prev.groupby(['three', 'bin', 'kind']).pts.agg(['sum', 'size'])
    c = (c['sum'] + k * mid.reindex(c.index.droplevel(2)).to_numpy()) / (c['size'] + k)
    return dict(top), dict(mid), dict(c)


def expected(s, table):
    top, mid, cell = table
    return np.array([cell.get((t, b, k), mid.get((t, b), top[t])) for t, b, k in zip(s.three, s.bin, s.kind)], float)


def replay(rows, team, starters, home, pb=None):
    """一場。rows = 逐球（次序已排好）；team = {球員: 球隊}；starters = {球隊: [正選]}；home = 主隊。
    回傳 (球員數, 每對隊友 [同場秒, 出手, 助攻], 每隊 [大比數領先秒, 落後秒])。陣容矛盾 raise Bad。
    如傳入 pb dict，會順手寫入舊 23 欄 _pb_ 原始累計（pb['S']、pb['tot']），確保底表同新表用完全同一批 ok 場重砌。"""
    S, pair, game = {p: dict.fromkeys(KEY, 0.) for p in team}, defaultdict(lambda: [0., 0., 0.]), {t: [0., 0.] for t in starters}
    prev, fouls, last, sitting = dict(starters), defaultdict(int), {}, set()
    on, opening, left = {}, set(), set()
    if pb is not None:
        pb['S'] = {p: dict.fromkeys(PB_KEY, 0.) for p in team}
        pb['tot'] = dict(sec=0., ng=0., cl=0.)

    def spend(dt, y, per):                                                      # 呢段時間嘅局面 = 上一球之後
        lead = y['home_score'] - y['away_score']
        close = per >= 4 and abs(lead) <= 10
        gt = bool(y.get('is_garbage_time', False))
        if pb is not None:
            pb['tot']['sec'] += dt; pb['tot']['ng'] += dt * (not gt); pb['tot']['cl'] += dt * close
        for t in on:
            m = lead if t == home else -lead
            up, dn = m >= BIG, m <= -BIG
            game[t][0] += dt * up; game[t][1] += dt * dn
            for a in on[t]:
                q = S[a]
                q['min'] += dt; q['up'] += dt * up; q['dn'] += dt * dn
                if per <= 4:
                    q[f'q{per}'] += dt
                if pb is not None:
                    pq = pb['S'][a]
                    pq['ng'] += dt * (not gt); pq['cl'] += dt * close
                    if per == 1 and a in opening and a not in left:
                        pq['first'] += dt
                for b in on[t]:
                    if a != b:
                        pair[a, b][0] += dt
        if per <= 2:
            for a in sitting:
                S[a]['fo'] += dt

    def count(a, key, j):                                                       # 出手／助攻，順手記邊個隊友喺場
        S[a][key] += 1
        for b in on[team[a]]:
            if a != b:
                pair[a, b][j] += 1
                pair[b, a]  # 零秒出手都要有反方向紀錄

    byper = defaultdict(list)
    for x in rows:
        byper[int(x['period'])].append(x)
    for per, r in sorted(byper.items()):
        L = 720. if per <= 4 else 300.
        start, came = [], set()
        for x in r:                                                             # 未換入就有動作或者被換出 = 開節已經喺場
            if x['is_substitution']:
                o = x['sub_out_player_id']
                if o in team and o not in came and o not in start:
                    start.append(o)
                came.add(x['sub_in_player_id'])
            elif oncourt_evidence(x):
                for k in ('athlete_id_1', 'shooter_player_id', 'assist_player_id', 'rebound_player_id'):
                    a = x[k]
                    if a in team and a not in came and a not in start:
                        start.append(a)
        on = {}
        for t in prev:
            mine = [a for a in start if team[a] == t]
            if per == 1 and not set(mine) <= set(prev[t]):
                raise Bad('正選矛盾', '第一節動作同官方正選矛盾')
            on[t] = set(prev[t]) if per == 1 else set(mine + [a for a in prev[t] if a not in mine and a not in came][:5 - len(mine)])
            if len(on[t]) != 5 or len(mine) > 5:
                raise Bad('陣容衝突', f'第 {per} 節開節陣容唔足五人')
            sitting -= on[t]
        if per == 1:
            opening, left = {a for t in on for a in on[t]}, set()
            if pb is not None:
                for a in opening:
                    pb['S'][a]['stints'] += 1
        if per > 2:
            sitting = set()
        clock = L
        for j, x in enumerate(r):
            s = x['start_quarter_seconds_remaining']
            now = clock if s != s else max(0., min(clock, float(s)))
            if clock > now:
                spend(clock - now, r[j - 1] if j else x, per)
            clock = now
            at = (per - 1) * 720 + L - clock
            if x['is_substitution']:
                o, i = x['sub_out_player_id'], x['sub_in_player_id']
                if not o or not i:
                    raise Bad('換人ID0', f'第 {per} 節 {o} -> {i}')
                if o not in team or i not in team or team[o] != team[i] or o not in on[team[o]] or i in on[team[i]]:
                    raise Bad('陣容衝突', f'第 {per} 節換人 {o} -> {i}')
                on[team[o]].discard(o)
                if per == 1:
                    left.add(o)
                if per <= 2 and fouls[o] == per + 1 and last[o][0] == per and at - last[o][1] <= QUICK:   # 第一節兩犯、第二節三犯
                    sitting.add(o)
                on[team[i]].add(i); sitting.discard(i)
                if pb is not None:
                    pb['S'][i]['stints'] += 1
                continue
            if x['foul_class'] in PERSONAL:
                for a in {x['foul_player_id'], x['athlete_id_2'] if x['foul_class'] == 'double_personal' else 0}:
                    if a in team:
                        S[a]['pf'] += 1; fouls[a] += 1; last[a] = (per, at)
            p = x['shooter_player_id'] or x['athlete_id_1']
            if x['is_field_goal'] and (p not in team or (x['assist_player_id'] and x['assist_player_id'] not in team)):
                raise Bad('名單外球員', f'第 {per} 節出手 {p}／助攻 {x["assist_player_id"]}')
            if x['is_field_goal']:
                if p not in on[team[p]] or (x['is_made_shot'] and x['assist_player_id'] in team and x['assist_player_id'] not in on[team[p]]):
                    raise Bad('陣容衝突', f'第 {per} 節出手或助攻球員唔在場')
                q, made = S[p], x['is_made_shot']
                count(p, 'fga', 1)
                q['load'] += 1; q['made'] += made; q['blk'] += x['is_blocked']; q['a1'] += made and x['is_and_one']
                a = x['assist_player_id']
                if made and a in team and team[a] == team[p]:
                    count(a, 'ast', 2)
                if pb is not None:
                    pq, dist = pb['S'][p], x['shot_distance']
                    is3 = bool(x.get('_three', x.get('three', False)))
                    is_rim = (dist == dist and dist is not None and dist <= 4) or x['shot_family'] in ('layup', 'dunk', 'tip')
                    pq['three' if is3 else 'rim' if is_rim else 'mid'] += 1
                    pq['trans'] += bool(x.get('is_transition', False)); pq['putb'] += bool(x.get('is_putback', False))
                    if made:
                        pq['asd'] += a > 0
                for m_on in on[team[p]]:
                    S[m_on]['tload'] += 1
                    if pb is not None and m_on != p:
                        pb['S'][m_on]['tma'] += 1; pb['S'][m_on]['tmm'] += bool(made)
            elif x['is_free_throw'] and p in team:
                S[p]['load'] += .44
                S[p]['fd'] += x['ft_number'] == 1 and x['ft_trip_kind'] in ('shooting', 'and_one')
                for a in on[team[p]]:
                    S[a]['tload'] += .44
            elif x['turnover_player_id'] in team:
                p = x['turnover_player_id']
                S[p]['load'] += 1
                for a in on[team[p]]:
                    S[a]['tload'] += 1
            elif pb is not None and x.get('is_rebound') and not x.get('is_deadball_rebound') and x['rebound_player_id'] in team:
                rp, off = x['rebound_player_id'], bool(x.get('is_offensive_rebound', False))
                pb['S'][rp]['or_' if off else 'dr'] += 1
                for t in on:
                    for a in on[t]:
                        pb['S'][a]['och' if (t == team[rp]) == off else 'dch'] += 1
        if clock > 0:
            spend(clock, r[-1], per)
        prev = {t: list(on[t]) for t in on}
    return S, pair, game


def coverage(g, box):
    """缺節、截斷、官方分鐘顯示有加時但逐球冇。"""
    if not np.isfinite(pd.to_numeric(g.period, errors='coerce')).all():
        raise Bad('缺值', '逐球.period')
    periods = sorted(g.period.astype(int).unique())
    if not periods or periods != list(range(1, max(4, periods[-1]) + 1)):
        raise Bad('缺節', periods)
    # 官方分鐘四捨五入，兩隊每人誤差合計通常遠少過半節。
    if (box.groupby('team_id').minutes.sum() > 240 + 25 * (periods[-1] - 4) + 12.5).any():
        raise Bad('缺節', '官方分鐘顯示有加時')
    ends = g.groupby('period').start_quarter_seconds_remaining.min()
    if ends.isna().any() or (ends > 0).any():
        raise Bad('截斷', ends[ends.isna() | (ends > 0)].to_dict())


def reconcile(g, b):
    """個人出手同命中以官方為準。逐球多咗嘅出手只接受一個解釋：嗰個人射失嘅節尾超遠投官方冇計（佢全部射失超遠投一齊唔計）。
    其他差異（包括節內事件大量遺失）一律剔場。回傳將唔計嘅超遠投改成非出手嘅逐球。"""
    f = g[g.is_field_goal]
    who = f.shooter_player_id.where(f.shooter_player_id != 0, f.athlete_id_1)
    off = b.set_index(b.athlete_id.astype(int))
    if not who.isin(off.index).all():
        raise Bad('名單外球員', sorted(set(who) - set(off.index)))
    n, made, heave = (who[m].value_counts().reindex(off.index, fill_value=0) for m in (f.is_field_goal, f.is_made_shot, f.is_end_period_heave & ~f.is_made_shot))
    gap = n - off.field_goals_attempted
    bad = ~((gap == 0) | (gap == heave)) | (made != off.field_goals_made)
    if bad.any():
        raise Bad('官方出手對唔上', '；'.join(f'{a} 逐球 {n[a]}/{made[a]} 官方 {off.field_goals_attempted[a]:g}/{off.field_goals_made[a]:g}' for a in off.index[bad]))
    drop = f.index[f.is_end_period_heave & ~f.is_made_shot & who.map(gap > 0).astype(bool)]
    g = g.assign(is_field_goal=g.is_field_goal & ~g.index.isin(drop))
    # 每位球員獨立對官方三分，唔同球員可以用唔同認法。
    explicit, distance = shots(g.assign(_explicit_three=True)), shots(g)
    def matches(s):
        n = s.who[s.three].value_counts().reindex(off.index, fill_value=0)
        m = s.who[s.three & s.is_made_shot].value_counts().reindex(off.index, fill_value=0)
        return (n == off.three_point_field_goals_attempted) & (m == off.three_point_field_goals_made)
    e, d = matches(explicit), matches(distance)
    if not (e | d).all():
        raise Bad('官方三分對唔上')
    who_all = g.shooter_player_id.where(g.shooter_player_id != 0, g.athlete_id_1)
    g = g.assign(_explicit_three=who_all.isin(off.index[e]))
    return g


def game(gid, st, g, b, c, *, agg_out=None):
    """一場：全部單場檢查都喺度，唔啱就 raise Bad；啱就回傳 (球員行, 配搭行, 出手)。"""
    if st == PLAYIN:
        raise Bad('附加賽')
    if st == st and st not in (REGULAR, PLAYOFF):
        raise Bad('非常規賽', f'season_type {st}')
    here = [x.team_id for x in (b, c) if x is not None] + ([g.team_id[g.team_id != 0]] if g is not None else [])
    seen = set(pd.concat(here).dropna().astype(int).tolist()) if here else set()
    if not seen <= set(range(1, CLUBS + 1)):                                   # 表演賽先認，缺表都唔會計入常規賽
        raise Bad('表演賽', sorted(seen))
    lost = [n for n, x in (('逐球', g), ('球員表', b), ('球隊表', c)) if x is None]
    if lost:
        raise Bad('缺表', '、'.join(lost))
    hole = [f'{n}.{k}' for n, x, ks in (('逐球', g, ('period', 'game_date')), ('球員表', b, ('athlete_id', 'team_id', 'game_date')), ('球隊表', c, ('team_id', 'game_date')))
            for k in ks if x[k].isna().any()]
    if hole:                                                                    # 單場空值只剔嗰場，唔會喺後面 int() 中止成季
        raise Bad('缺值', '、'.join(hole))
    dates = pd.to_datetime(pd.concat([x.game_date for x in (g, b, c)]), errors='coerce')
    if dates.isna().any() or dates.dt.normalize().nunique() != 1:
        raise Bad('日期矛盾')
    clubs, named = set(c.team_id.astype(int)), set(b.team_id.astype(int))
    if len(clubs) != 2 or named != clubs or b.team_id[b.home_away == 'home'].nunique() != 1:
        raise Bad('球隊不足', f'球隊表 {sorted(clubs)} 球員表 {sorted(named)}')
    twin = b.athlete_id.duplicated(keep=False) | (b.athlete_display_name.notna() & b[['team_id', 'athlete_display_name']].duplicated(keep=False))
    if twin.any():                                                              # 同人唔會同場打兩隊：名只喺同隊入面比，兩隊同名真人唔會誤剔
        raise Bad('同場重複身份', sorted(b.athlete_id[twin].astype(int).tolist()))
    g = g.sort_values(['period', 'game_play_number'], kind='stable')
    if (g.is_substitution & g.is_field_goal).any():
        raise Bad('事件矛盾', '同一事件同時換人同出手')
    coverage(g, b)
    active = g[g.apply(oncourt_evidence, axis=1)]
    seen_players = set(active[IDS[1:]].to_numpy().ravel())
    played = (b.minutes.fillna(0) > 0) | b.starter.fillna(False).astype(bool) | b.athlete_id.isin(seen_players)
    missing = b[OFFICIAL].isna()
    if (missing.any(axis=1) & (played | ~missing.all(axis=1))).any():
        raise Bad('缺值', '球員表上陣球員官方出手')
    b = b[played | ~b[OFFICIAL].isna().all(axis=1)]
    b = b.assign(starter=b.starter.astype('boolean').fillna(False).astype(bool), **{k: b[k].fillna(0) for k in [*OFFICIAL, 'minutes']})
    g = reconcile(g, b)
    b = b[(b.minutes.fillna(0) > 0) | b.athlete_id.isin(seen_players) | b.starter]
    starters = {t: b.athlete_id[b.starter & (b.team_id == t)].astype(int).tolist() for t in clubs}
    if any(len(v) != 5 for v in starters.values()):
        raise Bad('正選唔係五人', {t: len(v) for t, v in starters.items()})
    team = dict(zip(b.athlete_id.astype(int), b.team_id.astype(int)))
    sh = shots(g).assign(game_id=int(gid))
    g = g.assign(_three=False)
    g.loc[sh.index, '_three'] = sh['three'].to_numpy(bool)                    # 同 shot／agg 共用完全同一套三分認法
    pb = {} if agg_out is not None else None
    S, pr, big = replay(g.to_dict('records'), team, starters, int(b.team_id[b.home_away == 'home'].iloc[0]), pb=pb)
    off, head, rows = b.set_index(b.athlete_id.astype(int)), dict(game_id=int(gid), date=str(pd.Timestamp(b.game_date.iloc[0]).date())), []
    far = {a: round(q['min'] / 60 - off.minutes[a], 1) for a, q in S.items() if abs(q['min'] / 60 - off.minutes[a]) > MINGAP}
    if far:
        raise Bad('官方分鐘對唔上', far)
    three = sh.groupby('who').three.sum()                                       # 同 cs3 一樣用逐球三分認法，分子唔會大過分母
    opp_of = {t: next(x for x in clubs if x != t) for t in clubs}
    my_agg = []
    for a, q in S.items():
        o = off.loc[a]
        assert (q['fga'], q['made']) == (o.field_goals_attempted, o.field_goals_made), '對過官方之後重砌出手唔應該再唔同'
        rows.append(dict(head, player_id=a, team_id=team[a], pos=POS.get(o.athlete_position_abbreviation, ''), box_min=float(o.minutes), **q,
                         three=float(three.get(a, 0)), g_up=big[team[a]][0], g_dn=big[team[a]][1]))
        if pb is not None:
            pq = pb['S'][a]
            assert pq['three'] == float(three.get(a, 0)) and pq['rim'] + pq['mid'] + pq['three'] == q['fga'], '舊 23 欄出手拆分對唔上'
            my_agg.append(dict(head, player_id=a, team_id=team[a], opp_team_id=opp_of[team[a]], box_min=float(o.minutes),
                               min=q['min'], q1=q['q1'], load=q['load'], tload=q['tload'], fga=q['fga'], made=q['made'], ast=q['ast'],
                               **pq, g_sec=pb['tot']['sec'], g_ng=pb['tot']['ng'], g_cl=pb['tot']['cl']))
    if agg_out is not None:
        agg_out.extend(my_agg)
    return rows, [dict(head, player_id=a, mate_id=m, sec=v[0], fga=v[1], ast=v[2]) for (a, m), v in pr.items()], sh


def run(p, b, c, *, agg_out=None):
    """唯一入口：三張表用場次 ID 聯集，每場一行核對。回傳 (球員行, 配搭行, 核對表, ok 場出手)。"""
    if any(x.game_id.isna().any() for x in (p, b, c)):
        raise ValueError('來源缺 game_id，無法歸場')
    source = pd.concat([x[['game_id', 'game_date', 'season_type']] for x in (p, b, c)])
    meta = source.groupby('game_id').first()
    types = source.groupby('game_id').season_type.nunique()
    P, B, C = (dict(tuple(x.groupby('game_id'))) for x in (p, b, c))
    out, pairs, kept, ledger = [], [], [shots(p.iloc[:0]).assign(game_id=0)], []
    for gid, (day, st) in meta[['game_date', 'season_type']].iterrows():
        try:
            if types[gid] > 1:
                st = np.nan                                                   # 矛盾當未知，唔准避開常規賽上限
                raise Bad('賽事類型矛盾')
            r, pr, s = game(gid, st, P.get(gid), B.get(gid), C.get(gid), agg_out=agg_out)
            out += r; pairs += pr; kept.append(s)
            why = ('ok', '', '')
        except Bad as e:
            why = ('excluded', e.reason, e.detail)
        date = pd.to_datetime(day, errors='coerce')
        ledger.append(dict(zip(('game_id', 'date', 'season_type', 'status', 'reason', 'detail'), (int(gid), str(date.date()) if pd.notna(date) else '', st, *why))))
    return pd.DataFrame(out), pd.DataFrame(pairs), pd.DataFrame(ledger), pd.concat(kept, ignore_index=True)


def cap(ledger, y):
    """常規賽（season_type 2；唔知當常規）剔場多過 3% 成季停並列原因；未過上限都照印晒剔咗邊啲場。"""
    reg = ledger[(ledger.season_type.isna() | (ledger.season_type == REGULAR)) & ~ledger.reason.isin(NONREG)]
    bad = reg[reg.status != 'ok']
    rate = len(bad) / len(reg) if len(reg) else 1.
    why = '；'.join(f'{r} {len(x)} 場 {x.game_id.tolist()}' for r, x in ledger[ledger.status != 'ok'].groupby('reason'))
    po = ledger[ledger.season_type == PLAYOFF]                                  # 季後賽唔計上限（任務：扣除非常規賽），但照印比例
    print(y, f'核對 {len(ledger)} 場，ok {(ledger.status == "ok").sum()}，常規賽剔 {len(bad)}/{len(reg)}（{rate:.2%}），季後賽剔 {(po.status != "ok").sum()}/{len(po)}',
          why, flush=True)
    if rate > CAP:
        raise SystemExit(f'{y} 季常規賽剔場 {rate:.2%} 超過 {CAP:.0%}，成季停：{why}')


def select_seasons(src, out, first, latest):
    """只按資料質素由新到舊選連續季；失敗季都保存核對表。"""
    with locked(out, True):
        return _select_seasons(src, out, first, latest)


def invalidate_selection(out):
    # 必須喺獨佔鎖內執行，覆寫核對表之前先令舊證據失效。
    out = Path(out)
    marker, draft, tmp = out / 'select.未完成', out / 'EXP-草稿.md', out / 'EXP-草稿.tmp'
    marker.write_text('選季未完成，核對表不可當成完成結果。\n')
    draft.unlink(missing_ok=True)
    tmp.unlink(missing_ok=True)


def _select_seasons(src, out, first, latest):
    out = Path(out)
    invalidate_selection(out)
    marker, draft, tmp = out / 'select.未完成', out / 'EXP-草稿.md', out / 'EXP-草稿.tmp'
    passed, summary = [], []
    for y in range(latest, first - 1, -1):
        _, _, ledger, _ = run(*tables(src, y))
        ledger.to_csv(out / f'games.{y}.csv', index=False)
        reg = ledger[(ledger.season_type.isna() | (ledger.season_type == REGULAR)) & ~ledger.reason.isin(NONREG)]
        bad = reg[reg.status != 'ok']
        reasons = ledger[ledger.status != 'ok'].reason.value_counts().to_dict()
        summary.append(f'| {y} | {len(bad)}/{len(reg)} | {reasons} |')
        try:
            cap(ledger, y)
        except SystemExit:
            break
        passed.append(y)
    passed.sort()
    folds = [y for y in (2022, 2023, 2024, 2025, 2026) if passed and y >= passed[0] + 3]
    tmp.write_text('\n'.join([
        '# 資料質素選季草稿', '', '| 季 | 常規賽剔場／場數 | 全部剔場原因 |', '|---|---|---|', *summary,
        '', f'連續合資格季：{passed}；起始季：{passed[0] if passed else "無"}；原登記測試季最多剩 {len(folds)} 折：{folds}。',
        '舊底表仍含被剔場次，特徵與折數未驗證；未封存、未訓練。',
    ]) + '\n')
    tmp.replace(draft)
    marker.unlink()
    return passed


def with_xp(t, s, prev, season):
    """出手質素：今季 ok 場出手對上一季 ok 場聯盟表；pts、xp、接球三分由逐球出手位置計。"""
    # 上季每球都要有正確賽季同日期，亦要早過所有今季目標日。
    dates = pd.to_datetime(prev['game_date'], errors='coerce')
    target = pd.to_datetime(t['date'], errors='coerce')
    if prev.empty or dates.isna().any() or target.empty or target.isna().any() or prev['season'].isna().any() or not prev['season'].eq(season - 1).all() or dates.max().normalize() >= target.min().normalize():
        raise ValueError('上季出手賽季或日期不符')
    s = s.assign(xp=expected(s, league_table(prev)), cs3=s.three & (s.kind == 'catch'))
    x = s.groupby(['game_id', 'who'])[['pts', 'xp', 'cs3']].sum().rename_axis(['game_id', 'player_id']).reset_index()
    t = t.merge(x, on=['game_id', 'player_id'], how='left', validate='1:1')
    return t.assign(**{k: t[k].fillna(0.).astype(float) for k in ('pts', 'xp', 'cs3')})


def quality(d):
    s, x = shots(d), d[d.is_field_goal]
    q = x.shot_distance
    return dict(出手=len(s), 距離缺值=q.isna().mean(), 距離壞值=(~q.between(0, 94) & q.notna()).mean(), 零呎跳投=((q == 0) & (x.shot_family == 'jump_shot')).mean(),
                座標壞值=(x.coordinate_y.abs() > 100).mean(), 靠距離補認三分=(s.three & ~x.text.fillna('').str.contains('three point|3-pt|3pt', case=False) & (x.score_value != 3)).mean(),
                三分入面接球=(s.kind[s.three] == 'catch').mean())


def files_for(y):
    return [f'games.{y}.csv', f'shot.{y}.parquet', f'agg.{y}.parquet'] + ([] if y == FIRST else [f'deep.{y}.parquet', f'pair.{y}.parquet'])


def verify(out, y):
    """只讀同一次成功保存嘅完整檔案；缺標記、失敗重跑或中途斷線都停。"""
    out = Path(out)
    manifest = json.loads((out / f'done.{y}.json').read_text())
    if y != FIRST:
        verify(out, y - 1)
        previous = hashlib.sha256((out / f'shot.{y - 1}.parquet').read_bytes()).hexdigest()
        if manifest.get('上季出手') != previous:
            raise ValueError(f'{y} 季上季出手已變，必須重跑')
    for name in files_for(y):
        if manifest.get(name) != hashlib.sha256((out / name).read_bytes()).hexdigest():
            raise ValueError(f'{y} 季檔案未完成或已變：{name}')


def seal(out, y):
    out = Path(out)
    hashes = {n: hashlib.sha256((out / n).read_bytes()).hexdigest() for n in files_for(y)}
    if y != FIRST:
        verify(out, y - 1)
        hashes['上季出手'] = hashlib.sha256((out / f'shot.{y - 1}.parquet').read_bytes()).hexdigest()
    tmp = out / f'done.{y}.tmp'
    tmp.write_text(json.dumps(hashes, sort_keys=True))
    tmp.replace(out / f'done.{y}.json')


@contextmanager
def locked(out, exclusive):
    # 寫同讀都用同一把鎖，避免核對完先畀另一個重跑改檔。
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / '.deep.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def verify_all(out, first, latest):
    """逐季重砌完之後核齊 done.<y>.json 哈希鏈，並由已封存核對表重寫 EXP-草稿.md 及移走 select.未完成。"""
    out = Path(out)
    verify(out, latest)
    summary, passed = [], []
    for y in range(latest, first - 1, -1):
        ledger = pd.read_csv(out / f'games.{y}.csv')
        reg = ledger[(ledger.season_type.isna() | (ledger.season_type == REGULAR)) & ~ledger.reason.isin(NONREG)]
        bad = reg[reg.status != 'ok']
        reasons = ledger[ledger.status != 'ok'].reason.value_counts().to_dict()
        summary.append(f'| {y} | {len(bad)}/{len(reg)} | {reasons} |')
        passed.append(y)
    passed.sort()
    folds = [y for y in (2022, 2023, 2024, 2025, 2026) if passed and y >= passed[0] + 3]
    tmp = out / 'EXP-草稿.tmp'
    tmp.write_text('\n'.join([
        '# 資料質素選季草稿', '', '| 季 | 常規賽剔場／場數 | 全部剔場原因 |', '|---|---|---|', *summary,
        '', f'已封存合資格季：{passed}；起始季：{passed[0] if passed else "無"}；測試折 {len(folds)} 折：{folds}。',
        '底表重建流程須用同一批 games.<y>.csv（ok 場）及已封存 agg.<y>.parquet；未訓練、未判。',
    ]) + '\n')
    tmp.replace(out / 'EXP-草稿.md')
    (out / 'select.未完成').unlink(missing_ok=True)
    return passed


def main():
    if sys.argv[1] == '--select':
        years = select_seasons(sys.argv[2], sys.argv[3], 2011, 2026)
        print('合資格連續季：', years, '；暖身後最多可用測試折：', len([y for y in (2022, 2023, 2024, 2025, 2026) if years and y >= years[0] + 3]), flush=True)
        if years != list(range(2011, 2027)):
            raise SystemExit(f'選季未齊 2011–2026（實際 {years}），唔截季，停')
        return
    if sys.argv[1] == '--verify-all':
        years = verify_all(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
        print('已核齊封存季：', years[0], '至', years[-1], '（共', len(years), '季）', flush=True)
        return
    if sys.argv[1] == '--quality':
        for y in sys.argv[3:]:
            q = quality(clean(read(Path(sys.argv[2]) / f'pbp/play_by_play_{y}.parquet', COLS)))
            print(y, ' '.join(f'{k} {v:.4%}' if k != '出手' else f'{k} {v}' for k, v in q.items()), flush=True)
        raise SystemExit
    SRC, OUT, Y = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    OUT.mkdir(parents=True, exist_ok=True)
    invalidate_selection(OUT)
    (OUT / f'done.{Y}.json').unlink(missing_ok=True)
    agg_out = []
    t, p, L, s = run(*tables(SRC, Y), agg_out=agg_out)
    L.to_csv(OUT / f'games.{Y}.csv', index=False)                             # 先寫低再判上限，停咗都睇到原因
    cap(L, Y)
    s = s.assign(season=Y)
    s[SHOT].to_parquet(OUT / f'shot.{Y}.parquet', index=False)
    pd.DataFrame(agg_out).to_parquet(OUT / f'agg.{Y}.parquet', index=False)
    if Y == FIRST:
        seal(OUT, Y)
        raise SystemExit(print(Y, '第一季：留 ok 場出手同 agg 畀之後用', flush=True))
    verify(OUT, Y - 1)
    t = with_xp(t, s, pd.read_parquet(OUT / f'shot.{Y - 1}.parquet'), Y)          # 冇上一季檔就報錯，唔會靜靜用今季
    t.to_parquet(OUT / f'deep.{Y}.parquet', index=False); p.to_parquet(OUT / f'pair.{Y}.parquet', index=False)
    seal(OUT, Y)
    e = (t['min'] / 60 - t.box_min).abs()
    print(Y, len(t), '行', t.game_id.nunique(), '場；分鐘差中位', round(e.median(), 2), '九成內', round(e.quantile(.9), 2), '差多過 3 分鐘', round((e > 3).mean(), 4),
          '；期望分對實際', round(t.xp.sum() / t.pts.sum(), 4), '；因犯規離場人次', int((t.fo > 0).sum()), flush=True)


if __name__ == '__main__':
    if sys.argv[1] in ('--quality', '--select'):
        main()
    elif sys.argv[1] == '--verify-all':
        with locked(sys.argv[2], True):
            main()
    else:
        with locked(sys.argv[2], True):
            main()
