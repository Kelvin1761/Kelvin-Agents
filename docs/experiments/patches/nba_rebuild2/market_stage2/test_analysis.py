import unittest
import numpy as np
import pandas as pd
from scipy.stats import nbinom
import analyze

class AnalysisTests(unittest.TestCase):
    def test_timing_and_sydney_boundary(self):
        x=pd.DataFrame([
            ('2026-11-01','2026-11-02T00:00:00Z','2026-11-02T00:01:00Z'),
            ('2026-11-02','2026-11-03T00:00:00Z','2026-11-03T00:01:00Z'),
            ('2026-11-01','2026-11-02T00:00:00Z','2026-11-03T10:01:00Z'),
            ('2026-11-01',None,'2026-11-02T00:01:00Z'),
        ],columns=['date','end_utc','fetched_at'])
        got=analyze.eligible_boxes(x,pd.Timestamp('2026-11-02').date(),'2026-11-03',pd.Timestamp('2026-11-03T10:00:00Z'))
        self.assertEqual(got.tolist(),[True,False,False,False])
    def test_milestone_half_line_equivalence(self):
        r=2.5;mu=21.;x=20;p=r/(r+mu)
        self.assertAlmostEqual(nbinom.sf(x-1,r,p),sum(nbinom.pmf(k,r,p) for k in range(x,300)),places=12)
    def test_name_normalization(self):
        self.assertEqual(analyze.norm('Nikola Jokić'),analyze.norm('Nikola Jokic'))
        self.assertNotEqual(analyze.norm('Gary Trent Jr.'),analyze.norm('Gary Trent'))
    def test_bootstrap_and_calibration(self):
        d=pd.DataFrame({'date':['2026-10-23','2026-10-23','2026-10-25'],'status':['ok']*3,'p_B':[.6,.4,.7],'p_final':[.5,.5,.6], 'label':[1,0,1],'market_fair':[.5,.5,.6]})
        m,c=analyze.metrics(d); m2,c2=analyze.metrics(d)
        pd.testing.assert_frame_equal(m,m2);pd.testing.assert_frame_equal(c,c2)
        a=m[(m['subset']=='all') & (m.comparison=='B-final')].iloc[0]
        expected=np.mean([-np.log(.6)+np.log(.5),-np.log(.6)+np.log(.5),-np.log(.7)+np.log(.6)])
        self.assertAlmostEqual(a['mean'],expected);self.assertEqual(a.days,2)
        self.assertEqual(c[(c.subset=='all')&(c.arm=='B')]['n'].sum(),3)
    def test_invalid_probability_excluded(self):
        d=pd.DataFrame({'date':['2026-10-23','2026-10-25'],'status':['ok','ok'],'p_B':[.5,np.nan],'p_final':[.5,.5], 'label':[1,0],'market_fair':[.5,.5]})
        m,_=analyze.metrics(d);self.assertTrue(m.n.eq(1).all())
if __name__=='__main__':unittest.main()
