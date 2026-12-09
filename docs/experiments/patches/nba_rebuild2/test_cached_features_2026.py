"""Regression test: current game statistics do not enter ordinary features."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

import pandas as pd

SPEC = importlib.util.spec_from_file_location('cached_features', Path(__file__).with_name('build_cached_features_2026.py'))
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

class FeatureTimingTest(unittest.TestCase):
    def test_current_game_change_does_not_change_current_features(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); MODULE.ROOT=root
            player_rows=[]; team_rows=[]
            for n in (1,2,3):
                for team,opp in [('1','2'),('2','1')]:
                    base={'season':2026,'season_type':2,'date':f'2025-10-0{n}','game_id':str(n),'team_id':team,'opponent_team_id':opp,'home_away':'home' if team=='1' else 'away','athlete_id':team,'did_not_play':False}
                    player_rows.append(dict(base,**{k:10 for k in MODULE.STATS}))
                    team_rows.append(dict(base,PTS=10,FGA=80,FG3A=30,FTA=20,OREB=10,TOV=10))
            p=pd.DataFrame(player_rows); t=pd.DataFrame(team_rows)
            p.to_csv(root/'players_2026.csv.gz',index=False); t.to_csv(root/'teams_2026.csv.gz',index=False)
            MODULE.main(); before=pd.read_csv(root/'training_2026_partial.csv.gz')
            p.loc[p.game_id.eq('2') & p.team_id.eq('1'),'PTS']=40
            t.loc[t.game_id.eq('2') & t.team_id.eq('1'),'PTS']=40
            p.to_csv(root/'players_2026.csv.gz',index=False); t.to_csv(root/'teams_2026.csv.gz',index=False)
            MODULE.main(); after=pd.read_csv(root/'training_2026_partial.csv.gz')
            cols=[c for c in before if c.startswith('pre_')]
            pd.testing.assert_frame_equal(before.loc[before.game_id.eq(2),cols].reset_index(drop=True),after.loc[after.game_id.eq(2),cols].reset_index(drop=True))
            a=before.loc[(before.game_id.eq(3)) & (before.team_id.eq(1)),'pre_pts_season_mean'].iloc[0]
            b=after.loc[(after.game_id.eq(3)) & (after.team_id.eq(1)),'pre_pts_season_mean'].iloc[0]
            self.assertNotEqual(a,b)
            p.loc[p.game_id.eq('3') & p.team_id.eq('1'),'athlete_id']=None
            p.to_csv(root/'players_2026.csv.gz',index=False)
            MODULE.main(); quarantined=pd.read_csv(root/'training_2026_partial.csv.gz')
            self.assertNotIn(3, set(quarantined.game_id))

if __name__ == '__main__': unittest.main()
