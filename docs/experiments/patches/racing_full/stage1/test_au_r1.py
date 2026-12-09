import unittest
import numpy as np
import pandas as pd
from au_r1 import measure, metrics

class AUR1Tests(unittest.TestCase):
    def test_uniform_four_runner_race(self):
        race = pd.DataFrame({'finish_pos': [1, 2, 3, 4]})
        out = measure(race, np.zeros(4))
        self.assertAlmostEqual(out['loss_sum'], -3*np.log(.75)-np.log(.25))
        self.assertAlmostEqual(out['pl_top2'], 1/12)
        self.assertEqual((out['gold'],out['good']), (1,1))
        shifted = measure(race, np.full(4, 6.0))
        self.assertAlmostEqual(shifted['loss_sum'], out['loss_sum'])

    def test_paired_metrics_keep_only_shared_races(self):
        rows=[]
        for race,day in [('a','2026-09-01'),('b','2026-09-01'),('c','2026-09-02')]:
            for arm in ['E','M']:
                if race=='c' and arm=='M': continue
                rows.append(dict(race=race,date=day,arm=arm,n=4,loss_sum=2 if arm=='E' else 1,gold=1,good=0,pl_top2=.1))
        out=metrics(pd.DataFrame(rows),'E','M')
        self.assertEqual(out['races'],2)
        self.assertEqual(out['horses'],8)
        self.assertAlmostEqual(out['loss_sum_delta'],.25)
        np.testing.assert_allclose(out['loss_sum_ci95'], [.25,.25])

if __name__=='__main__': unittest.main()
