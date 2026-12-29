"""砌網球／NBA 逐維度研究表（EXP-20261224-34 NBA；網球版只用嚟診斷資料覆蓋）。只讀生產資料；冇任何賠率欄。
用法：build_tables.py tennis|nba <輸出資料夾>"""
import json
import math
import sqlite3
import sys
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
LAST = '2026-11-30'
HOLDOUT = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}
logit = lambda p: math.log(min(max(p, 1e-4), 1 - 1e-4) / (1 - min(max(p, 1e-4), 1 - 1e-4)))  # noqa: E731


def tennis(db):
    """開賽前最後一次預測封存嘅組件（現行公式 2026-07-13 起）；賽果要各來源一致。"""
    c = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True)
    won = defaultdict(set)
    for m, w in c.execute('select match_id,winner_player_id from match_results'):
        won[m].add(w)
    latest = {}
    for m, j, made, day, start, tour, a, b, tier, surface in c.execute(
            """select p.match_id,p.pricing_json,p.created_at,m.match_date,m.start_time_utc,m.tour,m.player_a_id,m.player_b_id,
               (select level from tournament_levels l where l.tournament_id=m.tournament_id limit 1),
               (select surface from tournament_levels l where l.tournament_id=m.tournament_id and surface is not null limit 1)
               from predictions p join matches m on m.id=p.match_id where p.created_at>='2026-07-13' and m.match_date<=? order by p.id""", (LAST,)):
        if start and made < start and len(won[m]) == 1 and won[m] <= {a, b}:
            model = json.loads(j)['pricing'].get('model') or {}
            parts = {k['name']: k for k in model.get('components') or []}
            if parts.get('serve_return_edge', {}).get('weight') == 1.1:
                latest[m] = (day, tour, a, b, tier, surface, int(won[m] == {a}), model['player_a_probability'], parts)
    past, ranks = defaultdict(list), defaultdict(list)
    for p, d, w, o in c.execute("select player_id,match_date,won,opponent_id from player_match_history where history_status='ACTIVE' and won is not null and match_date between '2026-01-01' and ?", (LAST,)):
        past[p].append((d[:10], o or 0, int(w)))
    past = {p: sorted(set(v)) for p, v in past.items()}
    for p, d, r in c.execute('select player_id,ranking_date,rank from rankings_history where rank is not null and length(ranking_date)=10 and source_provider<>\'mock\''):
        ranks[p].append((d[:10], int(r)))
    for v in ranks.values():
        v.sort()

    def history(p, day):
        cut = (date.fromisoformat(day) - timedelta(days=1)).isoformat()      # TennisExplorer 有時記早一日：只用前日之前
        rows = past.get(p, [])
        rows = rows[:bisect_left(rows, (cut,))]
        since = (date.fromisoformat(day) - timedelta(days=90)).isoformat()
        last10 = [r[2] for r in rows[-10:]]
        rank = ranks.get(p, [])
        k = bisect_left(rank, (cut,))
        fresh = k and rank[k - 1][0] >= since
        return dict(n90=sum(r[0] >= since for r in rows), win=(sum(last10) + 2) / (len(last10) + 4),
                    rest=min((date.fromisoformat(day) - date.fromisoformat(rows[-1][0])).days, 30) if rows else None,
                    rank=math.log(rank[k - 1][1]) if fresh else None)
    out = []
    for m, (day, tour, a, b, tier, surface, y, p, parts) in sorted(latest.items(), key=lambda x: (x[1][0], x[0])):
        ha, hb = history(a, day), history(b, day)
        gap = lambda k, s=1: None if ha[k] is None or hb[k] is None else s * (ha[k] - hb[k])  # noqa: E731
        edge = lambda k: parts[k]['probability'] - .5 if k in parts and parts[k].get('active') else 0.  # noqa: E731
        elo = lambda k: logit(parts[k]['probability']) if parts[k].get('active') else 0.  # noqa: E731
        out.append(dict(match_id=m, date=day, tour=tour, tier=str(tier or 'UNKNOWN').upper(), surface=str(surface or 'unknown').lower(), y=y,
                        z_rating_model=logit(p), z_rating_surface=elo('surface_elo_edge'), z_rating_overall=elo('overall_elo_edge'),
                        z_rating_rank_gap=gap('rank', -1), z_rating_has_rank=int(ha['rank'] is not None) - int(hb['rank'] is not None),
                        z_serve_edge=edge('serve_return_edge'), z_form_edge=edge('recent_form_edge'), z_rank_edge=edge('opponent_rank_bucket_edge'),
                        z_level_edge=edge('tournament_level_edge'), z_round_edge=edge('round_performance_edge'), z_pressure_edge=edge('pressure_edge'),
                        z_pressure_big=edge('big_match_edge'), z_h2h_edge=edge('head_to_head_edge'), z_rest_edge=edge('fatigue_edge'),
                        z_rest_days_gap=gap('rest'), z_form_n90_gap=gap('n90'), z_form_win10_gap=gap('win')))
    return pd.DataFrame(out)


def nba(box):
    """用正式 S 模型逐場向前重算；每個得分／籃板／助攻／三分一行，y = 實際多過模型中位附近嘅半分位。"""
    sys.path[:0] = [str(ROOT / '.agents/skills/nba')]
    from nba_engine import model as M
    b = pd.read_csv(box)
    sydney = lambda d, k: (date.fromisoformat(d) + timedelta(days=k)).isoformat()  # noqa: E731 - 美東一日會跨兩個悉尼日子，兩個都唔准掂留底日
    b = b[[sydney(d, 1) <= LAST and not {d, sydney(d, 1)} & HOLDOUT for d in b.game_date]].sort_values(['game_date', 'event_id'])
    kind = pd.read_csv(Path(__file__).with_name('nba_event_types.csv')).set_index('event_id').season_type
    b['kind'] = b.event_id.map(kind)
    if b.kind.isna().any():
        raise ValueError('有賽事冇類型')
    b = b[b.kind != 'play_in']                                   # 正式抽取唔計附加賽
    removed = [date.fromisoformat(h) - timedelta(days=k) for h in HOLDOUT for k in (0, 1)]
    opening = b.groupby('season').game_date.min().to_dict()
    cfg, F = M.config(), dict(zip(M.LOG_FIELDS, ('minutes', 'pts', 'reb', 'ast', 'fg3m', 'fga', 'fg3a', 'fta', 'fgm', 'ftm')))
    team = b.groupby(['season', 'kind', 'game_date', 'event_id', 'team', 'opponent'], as_index=False)[['pts', 'reb', 'ast', 'fg3m', 'fga', 'fta', 'tov', 'minutes']].sum()
    team['poss'] = team.fga + .44 * team.fta + team.tov
    team['margin'] = (team.groupby('event_id').pts.transform('sum') - 2 * team.pts).abs()
    b['load'] = b.fga + .44 * b.fta + b.tov
    team['rate48'] = 48 * team.poss / (team.minutes / 5)          # 加時賽要按實際分鐘折算
    b = b.merge(team[['event_id', 'team', 'rate48']], on=['event_id', 'team'])
    out, logs, clubs, league = [], defaultdict(list), defaultdict(list), defaultdict(list)
    mean = lambda v: sum(v) / len(v)  # noqa: E731
    for day, today in b.groupby('game_date', sort=True):
        season = today.season.iloc[0]
        hidden = any(0 < (date.fromisoformat(day) - x).days <= 7 for x in removed)      # 之前七日有賽事俾我哋剔走，休息日數會計錯，唔做樣本
        for r in today.itertuples():
            past = logs[r.player_id][::-1]                        # 新到舊；當日賽事全部計完先加入
            current = [x for x in past if x['season'] == season]  # 同正式抽取一樣：開季首 26 日兼今季未夠 10 場先補上季
            if len(current) >= 10 or (date.fromisoformat(day) - date.fromisoformat(opening[season])).days > 26:
                past = current
            mine, theirs = clubs[r.team, season], clubs[r.opponent, season]
            lg = league[season] if len(league[season]) >= 100 else league['2025-26']
            if hidden or len(past) < 5 or len(mine) < 3 or len(theirs) < 3 or len(lg) < 100:
                continue
            log = dict(dates=[x['date'] for x in past], seasons=[x['season'] for x in past], teams=[x['team'] for x in past],
                       **{f: [x[f] for x in past] for f in M.LOG_FIELDS})
            avg = {s: mean([x[s] for x in lg]) for s in ('PTS', 'REB', 'AST', 'FG3M', 'poss')}
            opp = dict(status='available', league_avg=avg, allowed={s: [x['allowed'][s] for x in theirs[::-1]] for s in M.STATS})
            now = current or past
            mins = [x['MIN'] for x in past]
            level = mean([x['MIN'] for x in now])
            gap = lambda rows: min((date.fromisoformat(day) - date.fromisoformat(rows[-1]['date'])).days, 7)  # noqa: E731
            week = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
            share = lambda rows: (sum(x['load'] for x in rows) + 1) / (sum(x['poss'] * x['MIN'] / 48 for x in rows) + 5)  # noqa: E731
            pace = lambda rows: mean([x['pace'] for x in rows[-10:]]) / avg['poss']  # noqa: E731
            for s in M.STATS:
                fit = M.season_fit(log, s, opp, season, r.team, cfg)
                if fit is None or fit['minutes'] < 15:            # 賽前預計上陣時間，唔用賽後實際分鐘篩選
                    continue
                at = math.floor(fit['mu'])
                per = lambda rows, s=s: (sum(x[s] for x in rows) + .5) / (sum(x['MIN'] for x in rows) + 10)  # noqa: E731
                values = [x[s] for x in past[:10]]
                recent = [x['allowed'][s] for x in theirs[-5:]]
                out.append(dict(
                    game_id=r.event_id, date=day, player_id=r.player_id, stat=s, y=int(getattr(r, F[s]) > at),
                    z_rate_model=logit(M.nb_tail(at + 1, fit['mu'], fit['k'])),
                    z_minutes_trend=math.log(fit['minutes'] / level), z_minutes_last=math.log((mins[0] + 5) / (level + 5)),
                    z_minutes_level=math.log(fit['minutes']), z_minutes_sd=float(np.std(mins[:10])), z_minutes_starter=mean([x['starter'] for x in past[:5]]),
                    z_rate_trend=math.log(max(fit['per_minute'], 1e-3) / per(now)), z_rate_l5=math.log(per(past[:5]) / per(now)),
                    z_rate_level=math.log(fit['mu']), z_rate_cv=float(np.std(values) / (mean(values) + 1)),
                    z_opp_factor=math.log(fit['opponent_factor']), z_opp_l5=math.log((mean(recent) + 1) / (avg[s] + 1)), z_opp_games=len(theirs),
                    z_rest_days=gap(mine) - 2, z_rest_games7=sum(x['date'] >= week for x in mine), z_rest_home=1 if r.home_away == 'home' else -1,
                    z_rest_opp_days=gap(theirs), z_usage_trend=math.log(share(past[:5]) / share(now)), z_usage_level=share(now), z_usage_last=share(past[:1]),
                    z_pace_factor=math.log(pace(mine) * pace(theirs)), z_pace_own=pace(mine), z_pace_opp=pace(theirs),
                    z_pace_margin=mean([x['margin'] for x in mine[-10:]])))
        for r in today.itertuples():
            logs[r.player_id].append(dict(date=day, season=season, team=r.team, starter=float(r.starter), load=r.load, poss=r.rate48,
                                          **{f: float(getattr(r, c)) for f, c in F.items()}))
        for event, two in team[team.game_date == day].groupby('event_id'):
            if len(two) != 2:
                continue
            for x, other in ((two.iloc[0], two.iloc[1]), (two.iloc[1], two.iloc[0])):
                clubs[x.team, season].append(dict(date=day, pace=48 * (x.poss + other.poss) / (2 * x.minutes / 5), margin=x.margin,
                                                  allowed={s: float(other[F[s]]) for s in M.STATS}))
                if x.kind == 'regular':                           # 正式聯盟平均只用常規賽
                    league[season].append(dict(poss=48 * float(x.poss) / (x.minutes / 5), **{s: float(x[F[s]]) for s in M.STATS}))
    return pd.DataFrame(out)


if __name__ == '__main__':
    kind, folder = sys.argv[1], Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    source = {'tennis': '/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db',
              'nba': '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-stat-sweep-dev-v2/dev_box.csv'}[kind]
    table = {'tennis': tennis, 'nba': nba}[kind](source)
    for i in range(1 if kind == 'tennis' else 4):
        part = table.iloc[i::(1 if kind == 'tennis' else 4)]
        part.to_csv(folder / f'{kind}.{i}.csv', index=False, float_format='%.6g')
    print(kind, len(table), table.date.min(), table.date.max(), '平均', round(table.y.mean(), 4))
