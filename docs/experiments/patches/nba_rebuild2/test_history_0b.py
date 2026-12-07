import unittest
from unittest.mock import patch
import pandas as pd
import history_0b as h

class HistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p,cls.t=h.load()

    def test_asof_ignores_same_day_and_future(self):
        games=self.p.loc[(self.p.season==2022)&(~self.p.quarantined),'date'].drop_duplicates().sort_values().head(4)
        p=self.p[self.p.date.isin(games)].copy(); t=self.t[self.t.date.isin(games)].copy()
        original=h.features(p,t)
        cutoff=games.iloc[2]
        affected=(p.date>=cutoff)&(~p.did_not_play)&(p.MIN>0)
        for col,value in {'PTS':999,'MIN':40,'FGM':10,'FGA':20,'FG3M':4,'FG3A':8,'FTM':3,'FTA':4}.items():
            p.loc[affected,col]=value
        for col in ['PTS','FGA','FTA','OREB','TOV']:
            t.loc[t.date>=cutoff,col]=999
        changed=h.features(p,t)
        cols=[c for c in original if c.startswith('pre_') or c=='structural']
        a=original[original.date<=cutoff].sort_values(['game_id','team_id','athlete_id'])[cols].reset_index(drop=True)
        b=changed[changed.date<=cutoff].sort_values(['game_id','team_id','athlete_id'])[cols].reset_index(drop=True)
        pd.testing.assert_frame_equal(a,b)

    def test_missing_player_id_quarantines_game(self):
        real=pd.read_csv
        def altered(path,*a,**kw):
            d=real(path,*a,**kw)
            if str(path).endswith('player_box_2022.csv.gz'):
                d.loc[0,'athlete_id']=float('nan')
            return d
        with patch.object(h.pd,'read_csv',side_effect=altered):
            p,t=h.load()
        game=p.loc[(p.season==2022)&p.athlete_id.isna(),'game_id'].iloc[0]
        self.assertTrue(p.loc[p.game_id==game,'quarantined'].all())
        self.assertTrue(t.loc[t.game_id==game,'quarantined'].all())
        self.assertNotIn(game,set(p.loc[~p.quarantined,'game_id']))

if __name__=='__main__': unittest.main()
