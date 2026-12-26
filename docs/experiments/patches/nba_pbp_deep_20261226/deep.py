"""NBA 逐球深入：逐球記錄 → 每個球員每場一行＋每對隊友每場一行（賽後數，只准用嚟計之後日子嘅特徵）。
deep.py <公開檔資料夾> <輸出夾> <季>          寫 deep.<季>.parquet、pair.<季>.parquet
deep.py --quality <公開檔資料夾> <季> [<季>…]  逐季報出手距離缺值同壞值
由 EXP-20261225-01 嘅 pbp.py 改成：落場重砌方法一樣，加出手質素、輪換形狀、同隊配搭。唔讀任何讓分／賠率欄。"""
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np, pandas as pd

BANNED = {'game_spread', 'home_team_spread', 'home_favorite', 'game_spread_available'}
HOLDOUT, LAST = ('2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'), '2026-11-30'       # 四日同 LAST 之後都唔准入表（同 dev_inventory 一樣，有測試核對）
FLAGS = ['is_field_goal', 'is_made_shot', 'is_free_throw', 'is_substitution', 'is_technical', 'is_pullup', 'is_step_back', 'is_fadeaway', 'is_turnaround',
         'is_driving', 'is_floater', 'is_running', 'is_cutting', 'is_putback', 'is_tip', 'is_blocked', 'is_and_one']
IDS = ['team_id', 'athlete_id_1', 'athlete_id_2', 'sub_in_player_id', 'sub_out_player_id', 'shooter_player_id', 'assist_player_id', 'rebound_player_id', 'turnover_player_id', 'foul_player_id']
COLS = ['game_id', 'game_date', 'game_play_number', 'period', 'start_quarter_seconds_remaining', 'home_score', 'away_score', 'shot_distance', 'coordinate_y', 'shot_family', 'score_value',
        'ft_number', 'ft_trip_kind', 'foul_class', 'text', *FLAGS, *IDS]
BOX = ['game_id', 'athlete_id', 'team_id', 'starter', 'minutes', 'home_away', 'game_date', 'athlete_position_abbreviation']
assert not BANNED & {*COLS, *BOX}
PERSONAL = {'shooting', 'shooting_block', 'personal', 'blocking', 'offensive', 'charge', 'loose_ball', 'take', 'transition_take', 'flagrant_1', 'flagrant_2',
            'away_from_play', 'inbound', 'clear_path', 'double_personal'}                      # 技術犯規唔計落個人犯規
CLUBS = 30                                                   # 正式球隊編號 1–30（2012–2026 季逐季核對過）；其餘係全明星／新秀表演賽，唔入往績
BIG, QUICK = 15, 30                                          # 大比數分差；犯規後幾多秒內被換出先當「因犯規離場」
KEY = ('min', 'q1', 'q2', 'q3', 'q4', 'up', 'dn', 'fo', 'pf', 'fga', 'made', 'pts', 'xp', 'three', 'cs3', 'blk', 'a1', 'fd', 'ast', 'load', 'tload')
POS = dict(PG='G', SG='G', G='G', SF='F', PF='F', F='F', GF='F', FC='F', C='C')


def allowed(dates):
    d = pd.to_datetime(dates)
    return ~d.isin(pd.to_datetime(list(HOLDOUT))) & (d <= pd.Timestamp(LAST))


def clean(d):
    d = d[allowed(d.game_date)].copy()
    d[FLAGS] = d[FLAGS].astype('boolean').fillna(False).astype(bool)
    d[IDS] = d[IDS].fillna(0).astype('int64')
    return d[d.team_id <= CLUBS]


def read_season(src, y):
    d = clean(pd.read_parquet(Path(src) / f'pbp/play_by_play_{y}.parquet', columns=COLS))
    b = pd.read_parquet(Path(src) / f'player/player_box_{y}.parquet', columns=BOX)
    active = pd.concat([d[['game_id', c]].rename(columns={c: 'athlete_id'}) for c in IDS if c != 'team_id']).drop_duplicates()
    b = b.merge(active.assign(_active=True), on=['game_id', 'athlete_id'], how='left')
    b = b[((b.minutes.fillna(0) > 0) | b._active.fillna(False) | b.starter.fillna(False)) & (b.team_id <= CLUBS) & allowed(b.game_date)].drop_duplicates(['game_id', 'athlete_id'])
    return d, b


def shots(d):
    """每次出手：係咪三分、點樣出手、距離格。壞距離（缺值、負數、長過場、「0 呎跳投」）自成一格，唔估。
    三分：射入有得分做準；射失好多只寫「27-foot step back jumpshot」，所以要用距離同底角位置補認，唔係射失三分會當咗中距離。"""
    f = d[d.is_field_goal].copy()
    text = f.text.fillna('')
    dist = f.shot_distance.where(f.shot_distance.between(0, 94))
    f['bad'] = dist.isna() | ((dist == 0) & (f.shot_family == 'jump_shot'))
    far = (dist >= 24) | ((dist >= 22) & f.coordinate_y.abs().between(22, 25))                 # 座標壞值（正負 2 億）過唔到 between
    says3 = (f.score_value == 3) | (~f.is_made_shot & text.str.contains('three point|3-pt|3pt', case=False))
    says2 = ~says3 & (f.is_made_shot | text.str.contains('two point', case=False))
    f['three'] = says3 | (~says2 & far)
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


def replay(rows, team, starters, home):
    """一場。rows = 逐球（次序已排好）；team = {球員: 球隊}；starters = {球隊: [正選]}；home = 主隊。
    回傳 (球員數, 每對隊友 [同場秒, 出手, 助攻], 每隊 [大比數領先秒, 落後秒])。"""
    S, pair, game = {p: dict.fromkeys(KEY, 0.) for p in team}, defaultdict(lambda: [0., 0., 0.]), {t: [0., 0.] for t in starters}
    prev, fouls, last, sitting = dict(starters), defaultdict(int), {}, set()
    on = {}

    def spend(dt, y, per):                                                      # 呢段時間嘅局面 = 上一球之後
        lead = y['home_score'] - y['away_score']
        for t in on:
            m = lead if t == home else -lead
            up, dn = m >= BIG, m <= -BIG
            game[t][0] += dt * up; game[t][1] += dt * dn
            for a in on[t]:
                q = S[a]
                q['min'] += dt; q['up'] += dt * up; q['dn'] += dt * dn
                if per <= 4:
                    q[f'q{per}'] += dt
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
            elif not x['is_technical']:
                for k in ('athlete_id_1', 'shooter_player_id', 'assist_player_id', 'rebound_player_id'):
                    a = x[k]
                    if a in team and a not in came and a not in start:
                        start.append(a)
        on = {}
        for t in prev:
            mine = [a for a in start if team[a] == t]
            on[t] = set(mine + [a for a in prev[t] if a not in mine and a not in came][:5 - len(mine)])
            if len(on[t]) != 5 or len(mine) > 5:
                raise ValueError(f'第 {per} 節開節陣容唔足五人')
            sitting -= on[t]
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
                if o not in team or i not in team or team[o] != team[i] or o not in on[team[o]] or i in on[team[i]]:
                    raise ValueError(f'第 {per} 節換人記錄同陣容衝突: {o} -> {i}')
                if o in team:
                    on[team[o]].discard(o)
                    if per <= 2 and fouls[o] > per and at - last[o] <= QUICK:   # 第一節兩犯、第二節三犯
                        sitting.add(o)
                if i in team:
                    on[team[i]].add(i); sitting.discard(i)
                continue
            if x['foul_class'] in PERSONAL:
                for a in {x['foul_player_id'], x['athlete_id_2'] if x['foul_class'] == 'double_personal' else 0}:
                    if a in team:
                        S[a]['pf'] += 1; fouls[a] += 1; last[a] = at
            p = x['shooter_player_id'] or x['athlete_id_1']
            if x['is_field_goal'] and (p not in team or (x['assist_player_id'] and x['assist_player_id'] not in team)):
                raise ValueError(f'第 {per} 節出手或助攻球員唔喺名單: {p}, {x["assist_player_id"]}')
            if x['is_field_goal'] and p in team:
                if p not in on[team[p]] or (x['is_made_shot'] and x['assist_player_id'] in team and x['assist_player_id'] not in on[team[p]]):
                    raise ValueError(f'第 {per} 節出手或助攻球員唔在場')
                q, made = S[p], x['is_made_shot']
                count(p, 'fga', 1)
                q['load'] += 1; q['made'] += made; q['pts'] += x['pts']; q['xp'] += x['xp']; q['three'] += x['three']
                q['cs3'] += x['three'] and x['kind'] == 'catch'; q['blk'] += x['is_blocked']; q['a1'] += made and x['is_and_one']
                a = x['assist_player_id']
                if made and a in team and team[a] == team[p]:
                    count(a, 'ast', 2)
                for a in on[team[p]]:
                    S[a]['tload'] += 1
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
        if clock > 0:
            spend(clock, r[-1], per)
        prev = {t: list(on[t]) for t in on}
    return S, pair, game


def aggregate(d, box, prev):
    """d、box = 今季；prev = 上一季逐球（只用嚟砌聯盟表）。"""
    s = shots(d)
    s['xp'] = expected(s, league_table(shots(prev)))
    d = d.join(s[['three', 'kind', 'pts', 'xp']])
    boxes, out, pairs = dict(tuple(box.groupby('game_id'))), [], []
    for gid, g in d.sort_values(['game_id', 'period', 'game_play_number'], kind='stable').groupby('game_id', sort=False):
        b = boxes.get(gid)
        if b is None or b.team_id.nunique() != 2:
            continue
        team = dict(zip(b.athlete_id.astype(int), b.team_id.astype(int)))
        first = b[b.starter.astype('boolean').fillna(False).astype(bool)]
        starters = {int(t): first.athlete_id[first.team_id == t].astype(int).tolist() for t in b.team_id.unique()}
        S, pr, big = replay(g.to_dict('records'), team, starters, int(b.team_id[b.home_away == 'home'].iloc[0]))
        info = {int(a): (float(m), POS.get(p, '')) for a, m, p in zip(b.athlete_id, b.minutes, b.athlete_position_abbreviation)}
        head = dict(game_id=int(gid), date=str(pd.Timestamp(b.game_date.iloc[0]).date()))
        out += [dict(head, player_id=a, team_id=team[a], pos=info[a][1], box_min=info[a][0], **q, g_up=big[team[a]][0], g_dn=big[team[a]][1]) for a, q in S.items()]
        pairs += [dict(head, player_id=a, mate_id=m, sec=v[0], fga=v[1], ast=v[2]) for (a, m), v in pr.items()]
    return pd.DataFrame(out), pd.DataFrame(pairs)


def quality(d):
    s, x = shots(d), d[d.is_field_goal]
    q = x.shot_distance
    return dict(出手=len(s), 距離缺值=q.isna().mean(), 距離壞值=(~q.between(0, 94) & q.notna()).mean(), 零呎跳投=((q == 0) & (x.shot_family == 'jump_shot')).mean(),
                座標壞值=(x.coordinate_y.abs() > 100).mean(), 靠距離補認三分=(s.three & ~x.text.fillna('').str.contains('three point|3-pt|3pt', case=False) & (x.score_value != 3)).mean(),
                三分入面接球=(s.kind[s.three] == 'catch').mean())


if __name__ == '__main__':
    if sys.argv[1] == '--quality':
        for y in sys.argv[3:]:
            q = quality(clean(pd.read_parquet(Path(sys.argv[2]) / f'pbp/play_by_play_{y}.parquet', columns=COLS)))
            print(y, ' '.join(f'{k} {v:.4%}' if k != '出手' else f'{k} {v}' for k, v in q.items()), flush=True)
        raise SystemExit
    SRC, OUT, Y = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    d, b = read_season(SRC, Y)
    before = clean(pd.read_parquet(SRC / f'pbp/play_by_play_{Y - 1}.parquet', columns=COLS))
    t, p = aggregate(d, b, before)
    OUT.mkdir(parents=True, exist_ok=True)
    t.to_parquet(OUT / f'deep.{Y}.parquet', index=False); p.to_parquet(OUT / f'pair.{Y}.parquet', index=False)
    e = (t['min'] / 60 - t.box_min).abs()
    print(Y, len(t), '行', t.game_id.nunique(), '場；分鐘差中位', round(e.median(), 2), '九成內', round(e.quantile(.9), 2), '差多過 3 分鐘', round((e > 3).mean(), 4),
          '；期望分對實際', round(t.xp.sum() / t.pts.sum(), 4), '；因犯規離場人次', int((t.fo > 0).sum()), flush=True)
