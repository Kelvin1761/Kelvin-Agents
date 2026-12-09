import unittest
import numpy as np
import pandas as pd
import travel

class TravelTests(unittest.TestCase):
    def game(self, date, game, opponent, location, team=2):
        return dict(season=2025,date=pd.Timestamp(date),game_id=game,team_id=team,opponent_team_id=opponent,home_away=location)

    def test_east_west_and_same_zone(self):
        p=pd.DataFrame([self.game('2025-01-01',1,12,'away'),self.game('2025-01-02',2,6,'away'),self.game('2025-01-03',3,9,'away'),self.game('2025-01-04',4,22,'away')])
        g=travel.schedule(p)
        self.assertTrue(np.isnan(g.x.iloc[0])); self.assertEqual(g.x.iloc[1:].tolist(),[2,0,0])

    def test_phoenix_daylight_saving(self):
        rows=[]
        for date1,date2,id1 in [('2025-01-01','2025-01-02',1),('2025-06-01','2025-06-02',3)]:
            rows += [self.game(date1,id1,21,'away'),self.game(date2,id1+1,2,'away')]
        g=travel.schedule(pd.DataFrame(rows))
        self.assertEqual(g.loc[g.game_id.isin([2,4]),'x'].tolist(),[2,3])

    def test_future_and_same_day_do_not_change_earlier_game(self):
        rows=[self.game('2025-01-01',1,12,'away'),self.game('2025-01-02',2,6,'away')]
        old=travel.schedule(pd.DataFrame(rows)); future=travel.schedule(pd.DataFrame(rows+[self.game('2025-01-03',3,9,'away')]))
        self.assertEqual(old.loc[old.game_id.eq(2),'x'].iloc[0],future.loc[future.game_id.eq(2),'x'].iloc[0])
        duplicate=travel.schedule(pd.DataFrame(rows+[self.game('2025-01-01',4,9,'away')]))
        self.assertTrue(pd.isna(duplicate.loc[duplicate.game_id.eq(2),'x'].iloc[0]))

    def test_zero_feature_preserves_predictions_and_minutes(self):
        y=np.array([3.,12.]); mu=np.array([5.,10.]); lr=np.array([1.,1.])
        from scipy.stats import nbinom
        d=pd.DataFrame({'actual_pts':y,'predicted_mean':mu,'logr':lr,'x':[0.,0.],'nll':travel.nll(y,mu,lr),'MIN':[20.,30.],'pre_MIN':[21.,28.]})
        for line in travel.LINES:
            p=nbinom.sf(int(line),np.exp(lr),np.exp(lr)/(np.exp(lr)+mu)); obs=(y>line).astype(float)
            d[f'logloss_{line}']=-(obs*np.log(p)+(1-obs)*np.log1p(-p))
        q=travel.evaluate(d,.4)
        for col in ['nll_diff','minutes_mae_diff']+[f'over_{line}_diff' for line in travel.LINES]: self.assertTrue(np.allclose(q[col],0))

if __name__=='__main__': unittest.main()
