import sys,pandas as pd
for y in range(2004,2027):
    p=pd.read_parquet(f'{sys.argv[1]}/player/player_box_{y}.parquet',columns=['game_id','team_id','team_abbreviation','minutes','season_type'])
    p=p[(p.minutes.fillna(0)>0)&p.season_type.isin([2,3])]; n=p.groupby('team_abbreviation').game_id.nunique()
    print(y,(n>=40).sum(),n[n>=40].min(),dict(n[n<40]))
