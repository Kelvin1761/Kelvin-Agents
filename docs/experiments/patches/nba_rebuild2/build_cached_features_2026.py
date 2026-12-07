#!/usr/bin/env python3
"""Build an exploratory single-season table from export_cached_2026.py output.

All ordinary features use strictly earlier US game dates. Conditional DNP sets
are post-game labels, NOT information that was necessarily known at 21:00.
This is not a multi-season or deployable training dataset.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd

ROOT = Path('/private/tmp/nba-hist')
STATS = ['MIN','PTS','FGM','FGA','FG3M','FG3A','FTM','FTA','OREB','DREB','AST','STL','BLK','TOV']


def main():
    p = pd.read_csv(ROOT/'players_2026.csv.gz', dtype={'game_id':str,'team_id':str,'opponent_team_id':str,'athlete_id':str})
    t = pd.read_csv(ROOT/'teams_2026.csv.gz', dtype={'game_id':str,'team_id':str,'opponent_team_id':str})
    # NBA teams use ESPN IDs 1..30 in this season; avoid All-Star teams and games.
    good = lambda s: s.str.fullmatch(r'\d+') & pd.to_numeric(s, errors='coerce').between(1,30)
    t = t[good(t.team_id) & good(t.opponent_team_id) & t.season_type.eq(2)].copy()
    p = p[p.game_id.isin(t.game_id)].copy()
    # Never learn from incomplete player attribution or mismatched team points.
    missing_id_games = set(p.loc[p.athlete_id.isna(), 'game_id'])
    points = p.assign(PTS=pd.to_numeric(p.PTS, errors='coerce')).groupby(['game_id','team_id'],as_index=False).PTS.sum(min_count=1)
    check = t[['game_id','team_id','PTS']].merge(points,on=['game_id','team_id'],how='left',validate='one_to_one',suffixes=('_team','_players'))
    mismatched = set(check.loc[pd.to_numeric(check.PTS_team,errors='coerce').ne(check.PTS_players),'game_id'])
    excluded = missing_id_games | mismatched
    t = t[~t.game_id.isin(excluded)].copy()
    p = p[~p.game_id.isin(excluded)].copy()
    if p.duplicated(['game_id','athlete_id']).any() or t.duplicated(['game_id','team_id']).any():
        raise ValueError('duplicate game keys')
    if p.duplicated(['date','athlete_id']).any() or t.duplicated(['date','team_id']).any():
        raise ValueError('same-day repeat; chronology must be reviewed')
    for field in STATS: p[field] = pd.to_numeric(p[field], errors='coerce')
    for field in ['PTS','FGA','FTA','OREB','TOV']: t[field] = pd.to_numeric(t[field], errors='coerce')
    t['game_possessions'] = t.FGA + .44*t.FTA - t.OREB + t.TOV
    opp = t[['game_id','team_id','PTS','game_possessions']].rename(columns={'team_id':'opponent_team_id','PTS':'allowed_pts','game_possessions':'opponent_possessions'})
    t = t.merge(opp,on=['game_id','opponent_team_id'],validate='one_to_one')
    t['pace_proxy'] = (t.game_possessions+t.opponent_possessions)/2
    t['def_rating_proxy'] = t.allowed_pts/t.pace_proxy*100
    t = t.sort_values(['team_id','date','game_id'])
    for col in ['pace_proxy','def_rating_proxy','FGA','FG3A','FTA']:
        t[col] = pd.to_numeric(t[col], errors='coerce')
        t['pre_team_'+col+'_last10'] = t.groupby('team_id',sort=False)[col].transform(lambda s:s.shift().rolling(10,min_periods=1).mean())
    context = t[['game_id','team_id']+[c for c in t if c.startswith('pre_team_')]]
    opponent_context = context.rename(columns={'team_id':'opponent_team_id', **{c:c.replace('pre_team_','pre_opp_') for c in context if c.startswith('pre_team_')}})
    # Infer prior availability only from rows marked as played with usable minutes.
    played = p[p.did_not_play.eq(False) & p.MIN.gt(0)].sort_values(['athlete_id','date','game_id']).copy()
    if played.empty: raise ValueError('no usable player records')
    player_group = played.groupby('athlete_id',sort=False)
    played['pre_rest_days'] = (pd.to_datetime(played.date)-pd.to_datetime(player_group.date.shift())).dt.days-1
    # Season means are shifted, as are rolling windows; no current result in features.
    played['pre_games'] = player_group.cumcount()
    for stat in STATS:
        played['pre_'+stat.lower()+'_season_mean'] = player_group[stat].transform(lambda s:s.shift().expanding(min_periods=1).mean())
        for window in (5,10):
            played[f'pre_{stat.lower()}_last{window}_mean'] = player_group[stat].transform(lambda s:s.shift().rolling(window,min_periods=1).mean())
    # Historical player share of team attempts, shifted before this game.
    team_attempts = t[['game_id','team_id','FGA','FG3A','FTA']].rename(columns={s:'team_'+s for s in ('FGA','FG3A','FTA')})
    played = played.merge(team_attempts, on=['game_id','team_id'], validate='many_to_one', sort=False)
    for stat in ('FGA','FG3A','FTA'):
        played['historic_'+stat+'_share'] = played[stat]/played['team_'+stat].replace(0,np.nan)
        group = played.groupby('athlete_id',sort=False)['historic_'+stat+'_share']
        for window in (5,10):
            played[f'pre_{stat.lower()}_share_last{window}'] = group.transform(lambda s:s.shift().rolling(window,min_periods=1).mean())
    played = played.drop(columns=[c for c in played if c.startswith('historic_') or c in ('team_FGA','team_FG3A','team_FTA')])
    # Recompute ratios from shifted totals, rather than averaging percentages.
    for num,den in [('PTS','MIN'),('FGA','MIN'),('FG3A','MIN'),('FTA','MIN'),('FGM','FGA'),('FG3M','FG3A'),('FTM','FTA')]:
        a='pre_'+num.lower()+'_season_mean'; b='pre_'+den.lower()+'_season_mean'
        played[f'pre_{num.lower()}_per_{den.lower()}_season'] = played[a]/played[b].replace(0,np.nan)
        for window in (5,10):
            a=f'pre_{num.lower()}_last{window}_mean'; b=f'pre_{den.lower()}_last{window}_mean'
            played[f'pre_{num.lower()}_per_{den.lower()}_last{window}'] = played[a]/played[b].replace(0,np.nan)
    # DNP set is conditional oracle information for research, not a pregame feature.
    dnp = p[p.did_not_play.eq(True)].groupby(['game_id','team_id']).athlete_id.apply(lambda x:json.dumps(sorted(x.unique().tolist()))).rename('oracle_box_dnp_ids').reset_index()
    played = played.merge(context,on=['game_id','team_id'],validate='many_to_one').merge(opponent_context,on=['game_id','opponent_team_id'],validate='many_to_one').merge(dnp,on=['game_id','team_id'],how='left',validate='many_to_one')
    played['oracle_box_dnp_ids'] = played.oracle_box_dnp_ids.fillna('[]')
    played['oracle_absence_is_complete'] = False
    played.to_csv(ROOT/'training_2026_partial.csv.gz',index=False,compression='gzip')
    print(json.dumps({'rows':len(played),'games':int(played.game_id.nunique()),'rows_with_prior_player_game':int(played.pre_games.gt(0).sum()),'nba_team_game_rows':len(t),'quarantined_missing_player_id_games':len(missing_id_games),'quarantined_score_mismatch_games':len(mismatched),'quarantined_unique_games':len(excluded),'description':'2025-26 regular NBA-team games only; conditional DNP is not PIT'},indent=2))

if __name__ == '__main__': main()
