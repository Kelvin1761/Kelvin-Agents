"""逐球記錄 → 每個球員每場一行（賽後數，下一步只准用嚟計之後日子嘅特徵）。pbp.py <公開檔資料夾> <輸出> <季> [場數上限]
唔讀任何讓分／賠率欄。落場時間由換人記錄重砌，同官方分鐘對數。"""
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np, pandas as pd
SRC, OUT, Y = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
COLS = ['coordinate_y', 'game_id', 'order_index', 'game_play_number', 'period', 'start_quarter_seconds_remaining', 'home_score', 'away_score', 'team_id', 'athlete_id_1', 'sub_in_player_id',
        'sub_out_player_id', 'shooter_player_id', 'assist_player_id', 'rebound_player_id', 'turnover_player_id', 'shot_distance', 'shot_family', 'score_value', 'is_field_goal', 'is_made_shot',
        'is_free_throw', 'is_rebound', 'is_offensive_rebound', 'is_deadball_rebound', 'is_substitution', 'is_technical', 'is_transition', 'is_putback', 'is_garbage_time', 'text']
d = pd.read_parquet(SRC / f'pbp/play_by_play_{Y}.parquet', columns=COLS)
# 2026-12-26 修正：射失三分好多冇寫「three point」，要用距離同底角位置補認（I277；同第六輪 deep.py 一樣）
says3 = d.text.fillna('').str.contains('three point|3-pt|3pt', case=False) | (d.score_value == 3)
says2 = ~says3 & (d.is_made_shot.fillna(False).astype(bool) | d.text.fillna('').str.contains('two point', case=False))
d['three'] = says3 | (~says2 & ((d.shot_distance.between(24, 94)) | (d.shot_distance.between(22, 94) & d.coordinate_y.abs().between(22, 25))))
d = d.drop(columns='text')
for c in ('is_field_goal', 'is_made_shot', 'is_free_throw', 'is_rebound', 'is_offensive_rebound', 'is_deadball_rebound', 'is_substitution', 'is_technical', 'is_transition', 'is_putback', 'is_garbage_time'):
    d[c] = d[c].fillna(False).astype(bool)
for c in ('athlete_id_1', 'sub_in_player_id', 'sub_out_player_id', 'shooter_player_id', 'assist_player_id', 'rebound_player_id', 'turnover_player_id', 'team_id'):
    d[c] = d[c].fillna(0).astype('int64')
box = pd.read_parquet(SRC / f'player/player_box_{Y}.parquet', columns=['game_id', 'athlete_id', 'team_id', 'starter', 'minutes', 'home_away', 'game_date'])
box = box[(box.minutes.fillna(0) > 0) & (box.team_id <= 30)]                       # 全明星／新秀表演賽唔入往績.drop_duplicates(['game_id', 'athlete_id'])
boxes = dict(tuple(box.groupby('game_id')))
KEY = ('min', 'ng', 'cl', 'q1', 'first', 'stints', 'dch', 'och', 'dr', 'or_', 'tmm', 'tma', 'load', 'tload', 'rim', 'mid', 'three', 'fga', 'asd', 'made', 'trans', 'putb', 'ast')
out = []
for n, (gid, g) in enumerate(d.sort_values(['game_id', 'period', 'game_play_number'], kind='stable').groupby('game_id', sort=False)):
    if len(sys.argv) > 4 and n >= int(sys.argv[4]):
        break
    b = boxes.get(gid)
    if b is None or b.team_id.nunique() != 2:
        continue
    team = dict(zip(b.athlete_id.astype(int), b.team_id.astype(int)))
    S = {p: dict.fromkeys(KEY, 0.) for p in team}
    tot = dict(sec=0., ng=0., cl=0.)
    prev = {t: [int(a) for a in b.athlete_id[(b.team_id == t) & b.starter.fillna(False).astype(bool)]] for t in b.team_id.unique()}
    for per, e in g.groupby('period'):
        r = e.to_dict('records')
        L = 720. if per <= 4 else 300.
        start, came = [], set()
        for x in r:                                                            # 未換入就有動作或者被換出 = 開節已經喺場
            if x['is_substitution']:
                o, i = x['sub_out_player_id'], x['sub_in_player_id']
                if o in team and o not in came and o not in start:
                    start.append(o)
                came.add(i)
            elif not x['is_technical']:
                for k in ('athlete_id_1', 'shooter_player_id', 'assist_player_id', 'rebound_player_id'):
                    a = x[k]
                    if a in team and a not in came and a not in start:
                        start.append(a)
        on = {}
        for t in prev:
            mine = [a for a in start if team[a] == t][:5]
            mine += [a for a in prev[t] if a not in mine and a not in came][:5 - len(mine)]
            on[t] = set(mine)
            for a in mine:
                S[a]['stints'] += per == 1
        if per == 1:
            opening, left = {a for t in on for a in on[t]}, set()
        clock = L
        for j, x in enumerate(r):
            s = x['start_quarter_seconds_remaining']
            now = clock if s != s else min(clock, float(s))
            dt = clock - now
            if dt > 0:                                                         # 呢段時間嘅局面 = 上一球之後
                y = r[j - 1] if j else x
                close = per >= 4 and abs(y['home_score'] - y['away_score']) <= 10
                gt = y['is_garbage_time']
                tot['sec'] += dt; tot['ng'] += dt * (not gt); tot['cl'] += dt * close
                for t in on:
                    for a in on[t]:
                        q = S[a]
                        q['min'] += dt; q['ng'] += dt * (not gt); q['cl'] += dt * close; q['q1'] += dt * (per == 1)
                        if per == 1 and a in opening and a not in left:
                            q['first'] += dt
            clock = now
            if x['is_substitution']:
                o, i = x['sub_out_player_id'], x['sub_in_player_id']
                if o in team:
                    on[team[o]].discard(o)
                    if per == 1:
                        left.add(o)
                if i in team:
                    on[team[i]].add(i); S[i]['stints'] += 1
                continue
            p = x['shooter_player_id'] or x['athlete_id_1']
            if x['is_field_goal'] and p in team:
                q, mates = S[p], on[team[p]]
                q['fga'] += 1
                kind = 'three' if x['three'] else 'rim' if x['shot_distance'] <= 4 or x['shot_family'] in ('layup', 'dunk', 'tip') else 'mid'
                q[kind] += 1; q['trans'] += x['is_transition']; q['putb'] += x['is_putback']; q['load'] += 1
                if x['is_made_shot']:
                    q['made'] += 1; q['asd'] += x['assist_player_id'] > 0
                    if x['assist_player_id'] in S:
                        S[x['assist_player_id']]['ast'] += 1
                for a in mates:
                    S[a]['tload'] += 1
                    if a != p:
                        S[a]['tma'] += 1; S[a]['tmm'] += x['is_made_shot']
            elif x['is_free_throw'] and p in team:
                S[p]['load'] += .44
                for a in on[team[p]]:
                    S[a]['tload'] += .44
            elif x['turnover_player_id'] in team:
                p = x['turnover_player_id']
                S[p]['load'] += 1
                for a in on[team[p]]:
                    S[a]['tload'] += 1
            elif x['is_rebound'] and not x['is_deadball_rebound'] and x['rebound_player_id'] in team:
                p, off = x['rebound_player_id'], x['is_offensive_rebound']
                S[p]['or_' if off else 'dr'] += 1
                for t in on:
                    for a in on[t]:
                        S[a]['och' if (t == team[p]) == off else 'dch'] += 1
        # 節尾剩低時間
        if clock > 0 and r:
            y = r[-1]
            close, gt = per >= 4 and abs(y['home_score'] - y['away_score']) <= 10, y['is_garbage_time']
            tot['sec'] += clock; tot['ng'] += clock * (not gt); tot['cl'] += clock * close
            for t in on:
                for a in on[t]:
                    S[a]['min'] += clock; S[a]['ng'] += clock * (not gt); S[a]['cl'] += clock * close; S[a]['q1'] += clock * (per == 1)
                    if per == 1 and a in opening and a not in left:
                        S[a]['first'] += clock
        prev = {t: list(on[t]) for t in on}
    m = dict(zip(b.athlete_id.astype(int), b.minutes))
    for a, q in S.items():
        out.append(dict(game_id=int(gid), date=str(b.game_date.iloc[0]), player_id=a, team_id=team[a], box_min=float(m[a]), **q, g_sec=tot['sec'], g_ng=tot['ng'], g_cl=tot['cl']))
t = pd.DataFrame(out)
OUT.mkdir(parents=True, exist_ok=True)
t.to_parquet(OUT / f'agg.{Y}.parquet', index=False)
e = (t['min'] / 60 - t.box_min).abs()
print(Y, len(t), '行', t.game_id.nunique(), '場；分鐘差中位', round(e.median(), 2), '九成內', round(e.quantile(.9), 2), '差多過 3 分鐘', round((e > 3).mean(), 4), '每隊平均', round((t.groupby(['game_id', 'team_id'])['min'].sum() / 300).mean(), 2), flush=True)
