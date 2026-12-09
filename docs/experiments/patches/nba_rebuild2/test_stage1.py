import unittest
import numpy as np
import pandas as pd
import stage1

class Stage1Test(unittest.TestCase):
    def test_paired_bootstrap_resamples_entire_day(self):
        d=pd.DataFrame({'date':['a','a','b'],'x':[1.,1.,3.],'y':[2.,2.,4.]})
        out=stage1.bootstrap(d,['x','y'],n=500,seed=4)
        self.assertAlmostEqual(out['y'][0]-out['x'][0],1)
        self.assertAlmostEqual(out['y'][1]-out['x'][1],1)
        self.assertAlmostEqual(out['y'][2]-out['x'][2],1)

    @unittest.skipUnless(stage1.DATA.joinpath('features.csv.gz').exists() and stage1.ROOT.joinpath('players_2026.csv.gz').exists(), 'offline stage 0b data unavailable')
    def test_current_and_future_box_changes_do_not_change_prior_features(self):
        f=stage1.source(); f=f[f.season==2024].copy(); dates=sorted(f.date.unique())[:35]; f=f[f.date.isin(dates)].copy(); cutoff=dates[24]
        original=stage1.build(f)
        changed=f.copy(); mask=changed.date>=cutoff
        for col in ['OREB','DREB','AST','STL','BLK','FGM','FGA','FG3M','FG3A','TOV']:
            changed.loc[mask,col]=changed.loc[mask,col].fillna(0)+3
        updated=stage1.build(changed)
        keys=['game_id','team_id','athlete_id']; cols=['proxy','struct_REB','struct_AST','struct_STL','struct_BLK','pre_REB','pre_AST','pre_STL','pre_BLK','pre_3PM']
        a=original.loc[original.date<=cutoff,keys+cols].sort_values(keys).reset_index(drop=True)
        b=updated.loc[updated.date<=cutoff,keys+cols].sort_values(keys).reset_index(drop=True)
        pd.testing.assert_frame_equal(a,b)

    def test_three_point_model_predicts_without_actual_attempts(self):
        tr=pd.DataFrame({'pre_MIN':[20.,30.,25.,35.]*10,'pre_FG3A_rate':[.1,.2,.15,.18]*10,'FG3A':[2,6,4,6]*10})
        te=pd.DataFrame({'pre_MIN':[25.,30.],'pre_FG3A_rate':[.2,.1],'pre_FG3M':[15.,8.], 'pre_FG3A':[40.,25.], '3PM':[2,0]})
        a=stage1.three_mixture(tr,te)
        te['FG3A']=[1000,0]
        b=stage1.three_mixture(tr,te)
        np.testing.assert_allclose(a['p1.5'],b['p1.5'])
        self.assertTrue((a['p0.5']>=a['p1.5']).all())
        self.assertTrue(np.isfinite(a.nll).all())

if __name__=='__main__': unittest.main()
