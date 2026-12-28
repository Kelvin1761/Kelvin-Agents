"""用同一份 games.<y>.csv（status == 'ok'）逐季重建 102 欄底表（賽前可知，冇賠率／讓分）。
由 nba_player_distribution_20261224/build.py 移植，公式、權重同 nba_engine.model 原封不動，
淨係加咗：y >= deep.FIRST 一律要先過 deep.verify(agg, y) 並只讀 status == 'ok' 場次；日期經 deep.allowed() 把關。
用法：build_base.py <公開檔資料夾> <repo 根> <agg 夾> <輸出夾 base102> <季完結年> [--limit N]"""
import gc, hashlib, json, sys
from collections import defaultdict, deque
from contextlib import nullcontext
from datetime import date
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import deep  # noqa: E402

REN = dict(minutes='MIN', points='PTS', rebounds='REB', assists='AST', three_point_field_goals_made='FG3M', field_goals_attempted='FGA',
           three_point_field_goals_attempted='FG3A', free_throws_attempted='FTA', field_goals_made='FGM', free_throws_made='FTM',
           offensive_rebounds='OREB', defensive_rebounds='DREB', turnovers='TOV', steals='STL', blocks='BLK', fouls='PF')
NUM = list(REN.values())
RATES = ('PTS', 'REB', 'AST', 'FG3M', 'FGA', 'FG3A', 'FTA', 'OREB', 'TOV')


def load_ok_ids(agg, y):
    deep.verify(agg, y)
    L = pd.read_csv(agg / f'games.{y}.csv', usecols=['game_id', 'status'])
    if L.game_id.isna().any():
        raise ValueError(f'{y} games CSV 缺 game_id')
    return set(L.loc[L.status == 'ok', 'game_id'].astype('int64').tolist())


def load(src, y, ok_ids):
    p = pd.read_parquet(src / f'player/player_box_{y}.parquet').rename(columns=REN)
    dt = pd.to_datetime(p.game_date, errors='coerce')
    if ok_ids is not None:
        p = p[p.game_id.isin(ok_ids)].copy()
        dt = dt.loc[p.index]
    p = p[dt.notna()].copy()
    dt = dt.loc[p.index].dt.normalize()
    p = p[deep.allowed(dt)].copy()
    dt = dt.loc[p.index]
    p['date'], p['season'] = dt.dt.strftime('%Y-%m-%d'), y
    p = p[(p.MIN.fillna(0) > 0) & p.season_type.isin([2, 3])].copy()
    size = p.groupby('team_id').game_id.nunique()
    p = p[p.team_id.isin(size.index[size >= 40]) & p.opponent_team_id.isin(size.index[size >= 40])]   # 剔全明星隊（與 ok 核對表雙重把關）
    p[NUM] = p[NUM].fillna(0).astype(float)
    p['pos'] = p.athlete_position_abbreviation.map(deep.POS).fillna('F')
    p['home'] = p.home_away.eq('home')
    keep = ['game_id', 'season', 'season_type', 'date', 'athlete_id', 'team_id', 'team_abbreviation', 'opponent_team_id', 'starter', 'home', 'pos', *NUM]
    p = p[keep].drop_duplicates(['game_id', 'athlete_id'])
    return p[p.groupby('game_id').team_id.transform('nunique') == 2]


def mean(v):
    return sum(v) / len(v)


def ew(rows, key, half, prior_rows, prior=30.0):
    """每分鐘產量：指數衰減，向自己整段平均收縮。"""
    w = [.5 ** (i / half) for i in range(len(rows))]
    base = (sum(x[key] for x in prior_rows) + .2) / (sum(x['MIN'] for x in prior_rows) + 12)
    return (sum(a * x[key] for a, x in zip(w, rows)) + prior * base) / (sum(a * x['MIN'] for a, x in zip(w, rows)) + prior)


def fingerprint(agg, out, year):
    paths = [agg / f'done.{k}.json' for k in (year - 1, year)] + [out / f'{k}.{year}.csv' for k in ('feat', 'label')]
    return {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def build_season(src, repo, agg, out, year, limit=0, already_locked=False):
    assert year <= 2026, '2026-27 季有留底日，唔准入表'
    assert year - 1 >= deep.FIRST, f'底表需要 {year - 1} 季 ok 核對表，但 deep.FIRST={deep.FIRST}'
    sys.path.insert(0, str(repo / '.agents/skills/nba'))
    from nba_engine import model as M  # noqa: E402
    fields = list(M.LOG_FIELDS)
    assert set(fields) <= set(NUM), fields

    with nullcontext() if already_locked else deep.locked(agg, False):
        ok_map = {y: load_ok_ids(agg, y) for y in range(deep.FIRST, year + 1)}
        box = pd.concat([load(src, y, ok_map[y]) for y in (year - 1, year)]).sort_values(['date', 'game_id', 'team_id', 'athlete_id'], kind='stable')
        career = defaultdict(int)
        for y in range(2002, year - 1):
            # 2002–2010 無逐球核對表，只作 z_minutes_career 計次（與原 build.py 一致）
            part = load(src, y, ok_map.get(y))
            for a, n in part.athlete_id.value_counts().items():
                career[a] += int(n)
            del part
        gc.collect()

    assert not set(box.columns) & deep.BANNED
    cfg = M.config()
    logs, clubs, league, lpos = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(lambda: deque(maxlen=3000))
    roster = defaultdict(deque)
    opening = box.groupby('season').date.min().to_dict()
    feats, labels, done = [], [], 0
    for day, today in box.groupby('date', sort=True):
        season, D = int(today.season.iloc[0]), date.fromisoformat(day)
        rows = today.to_dict('records')
        if season == year:
            cache = {}
            lg = league[season] if len(league[season]) >= 100 else league[season - 1]
            avg = {s: mean([x[s] for x in lg]) for s in (*M.STATS, 'poss', 'PTS')} if len(lg) >= 100 else None
            for r in rows:
                past = logs[r['athlete_id']][::-1]
                current = [x for x in past if x['season'] == season]
                if len(current) >= 10 or (D - date.fromisoformat(opening[season])).days > 26:
                    past = current
                mine, theirs = clubs[r['team_id'], season], clubs[r['opponent_team_id'], season]
                if avg is None or len(past) < 5 or len(mine) < 3 or len(theirs) < 3:
                    continue
                log = dict(dates=[x['date'] for x in past], seasons=[x['season'] for x in past], teams=[x['team'] for x in past],
                           **{f: [x[f] for x in past] for f in fields})
                opp = dict(status='available', league_avg=avg, allowed={s: [x['allowed'][s] for x in theirs[::-1]] for s in M.STATS})
                fits = {s: M.season_fit(log, s, opp, season, r['team_abbreviation'], cfg) for s in M.STATS}
                if any(f is None for f in fits.values()) or fits['PTS']['minutes'] < 15:
                    continue
                now = current or past
                mins = [x['MIN'] for x in past]
                full = logs[r['athlete_id']][::-1]
                gap = lambda z, c=9: min((D - date.fromisoformat(z[-1]['date'])).days, c)  # noqa: E731
                share = lambda z: (sum(x['load'] for x in z) + 1) / (sum(x['poss'] * x['MIN'] / 48 for x in z) + 5)  # noqa: E731
                f = dict(game_id=int(r['game_id']), date=day, player_id=int(r['athlete_id']), team_id=int(r['team_id']),
                         z_minutes_s=fits['PTS']['minutes'], z_minutes_last=mins[0], z_minutes_last2=mean(mins[:2]), z_minutes_m5=mean(mins[:5]),
                         z_minutes_m10=mean(mins[:10]), z_minutes_season=mean([x['MIN'] for x in now]), z_minutes_sd10=float(np.std(mins[:10])),
                         z_minutes_max10=max(mins[:10]), z_minutes_min10=min(mins[:10]), z_minutes_start1=past[0]['starter'],
                         z_minutes_start5=mean([x['starter'] for x in past[:5]]), z_minutes_startall=mean([x['starter'] for x in now]),
                         z_minutes_games=len(current), z_minutes_career=career[r['athlete_id']] + len(full),
                         z_minutes_pf=ew(past, 'PF', 20, past), z_minutes_newteam=float(past[0]['team'] != r['team_abbreviation']),
                         z_minutes_missed=min(sum(x['date'] > full[0]['date'] for x in mine), 15))
                last = list(roster[r['team_id'], season])
                regular = defaultdict(float)
                for g in last[-10:]:
                    for a, m in g.items():
                        regular[a] += m / len(last[-10:])
                f['z_minutes_vacated'] = sum(m for a, m in regular.items() if a not in last[-1] and a != r['athlete_id'])   # 上一場缺陣隊友（唔係今場）
                f['z_minutes_vacpos'] = sum(m for a, m in regular.items() if a not in last[-1] and a != r['athlete_id'] and logs[a][-1]['pos'] == r['pos'])
                for s in M.STATS:
                    k = s.lower()
                    f[f'z_rate_s_{k}'], f[f'z_rate_pm_{k}'] = fits[s]['mu'], fits[s]['per_minute']
                    f[f'z_rate_k_{k}'] = fits[s]['k']
                    f[f'z_opp_f_{k}'] = fits[s]['opponent_factor']
                    f[f'z_opp_l5_{k}'] = mean([x['allowed'][s] for x in theirs[-5:]]) / avg[s]
                    v = [x[s] for x in past[:10]]
                    f[f'z_rate_sd_{k}'], f[f'z_rate_last_{k}'] = float(np.std(v)), v[0]
                    f[f'z_rate_med_{k}'] = float(np.median(v))
                    ref = lpos[r['pos'], s]
                    faced = [x for g in theirs[-15:] for x in g['pos'][r['pos']]]
                    lr = sum(ref) / max(sum(lpos[r['pos'], 'MIN']), 1)
                    f[f'z_opp_pos_{k}'] = ((sum(x[s] for x in faced) + 400 * lr) / (sum(x['MIN'] for x in faced) + 400)) / lr if lr > 0 else 1.0
                for s in RATES:
                    f[f'z_rate_e5_{s.lower()}'], f[f'z_rate_e40_{s.lower()}'] = ew(past, s, 5, past), ew(past, s, 40, full)
                made = lambda a, b, p0, n0: (sum(x[a] for x in past) + p0 * n0) / (sum(x[b] for x in past) + n0)  # noqa: E731
                f['z_rate_p3'], f['z_rate_ft'] = made('FG3M', 'FG3A', .36, 100), made('FTM', 'FTA', .78, 50)
                f['z_rate_p2'] = (sum(x['FGM'] - x['FG3M'] for x in past) + 52) / (sum(x['FGA'] - x['FG3A'] for x in past) + 100)
                f.update(z_usage_level=share(now), z_usage_l5=share(past[:5]), z_usage_last=share(past[:1]),
                         z_usage_posg=float(r['pos'] == 'G'), z_usage_posc=float(r['pos'] == 'C'))
                for tag, z in (('own', mine), ('opp', theirs)):
                    key = (tag, r['team_id'])
                    if key not in cache:
                        t = z[-20:]
                        cache[key] = {f'z_pace_{tag}': mean([x['pace'] for x in t]), f'z_pace_{tag}5': mean([x['pace'] for x in t[-5:]]),
                                      f'z_pace_{tag}off': mean([x['off'] for x in t]), f'z_pace_{tag}def': mean([x['def'] for x in t]),
                                      f'z_pace_{tag}net': mean([x['net'] for x in t]), f'z_pace_{tag}abs': mean([abs(x['net']) for x in t]),
                                      f'z_rest_{tag}days': gap(z), f'z_rest_{tag}g7': sum((D - date.fromisoformat(x['date'])).days <= 7 for x in z[-6:])}
                    f.update(cache[key])
                f.update(z_pace_league=avg['poss'], z_rest_home=float(r['home']), z_rest_player=gap(logs[r['athlete_id']], 30),
                         z_rest_playoff=float(r['season_type'] == 3), z_rest_day=(D - date.fromisoformat(opening[season])).days)
                feats.append(f)
                labels += [(f['game_id'], day, f['player_id'], s, int(r[s])) for s in ('MIN', *M.STATS)]
        # 當日賽事計完先入歷史
        games = today.groupby(['game_id', 'team_id'])[NUM].sum()
        poss = games.FGA + .44 * games.FTA + games.TOV - games.OREB
        old = games.FGA + .44 * games.FTA + games.TOV
        for r in rows:
            logs[r['athlete_id']].append(dict({k: r[k] for k in NUM}, date=day, season=season, team=r['team_abbreviation'], starter=float(r['starter']), pos=r['pos'],
                                              load=r['FGA'] + .44 * r['FTA'] + r['TOV'], poss=48 * old[r['game_id'], r['team_id']] / (games.MIN[r['game_id'], r['team_id']] / 5)))
            for s in (*M.STATS, 'MIN'):
                lpos[r['pos'], s].append(r[s])
        for gid, g in today.groupby('game_id'):
            kind, two = int(g.season_type.iloc[0]), [int(t) for t in g.team_id.unique()]
            for a, b in (two, two[::-1]):
                P = (poss[gid, a] + poss[gid, b]) / 2
                faced = defaultdict(list)
                for r in g[g.team_id == b].to_dict('records'):
                    faced[r['pos']].append(r)
                off, de = 100 * games.PTS[gid, a] / P, 100 * games.PTS[gid, b] / P
                clubs[a, season].append(dict(date=day, pace=48 * P / (games.MIN[gid, a] / 5), off=off, net=off - de, pos=faced,
                                             allowed={s: float(games[s][gid, b]) for s in M.STATS}, **{'def': de}))
                q = roster[a, season]
                q.append({r['athlete_id']: r['MIN'] for r in g[g.team_id == a].to_dict('records')})
                if len(q) > 10:
                    q.popleft()
                if kind == 2:
                    league[season].append(dict({s: float(games[s][gid, a]) for s in M.STATS}, poss=48 * P / (games.MIN[gid, a] / 5)))
        done += season == year
        if limit and done >= limit:
            break
    t = pd.DataFrame(feats)
    if t.empty or t.isna().any().any() or np.isinf(t.select_dtypes('number')).any().any():
        raise ValueError(f'{year} 底表空或者有缺值／無限大')
    assert len([c for c in t.columns if c.startswith('z_')]) == 102, f'非逐球特徵應為 102 欄，實際 {t.shape[1]}'
    out.mkdir(parents=True, exist_ok=True)
    (out / f'done.{year}.json').unlink(missing_ok=True)
    t.to_csv(out / f'feat.{year}.csv', index=False, float_format='%.5g')
    pd.DataFrame(labels, columns=['game_id', 'date', 'player_id', 'stat', 'y']).to_csv(out / f'label.{year}.csv', index=False)
    if not limit:
        (out / f'done.{year}.json').write_text(json.dumps(fingerprint(agg, out, year), sort_keys=True))
    print(year, len(t), '行', t.shape[1], '欄', t.game_id.nunique(), '場', t.date.min(), t.date.max(),
          f'（ok 場：{len(ok_map[year])}；2002–2010 僅作 career 計次）', flush=True)


def main():
    src, repo, agg, out, year = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), int(sys.argv[5])
    limit = int(sys.argv[7]) if len(sys.argv) > 7 and sys.argv[6] == '--limit' else 0
    build_season(src, repo, agg, out, year, limit=limit)


if __name__ == '__main__':
    main()
