import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import pandas as pd
from hkjc_r4 import enrich, fit_offset

class ResidualTests(unittest.TestCase):
    def test_zero_features_keeps_offset_and_strong_penalty_shrinks(self):
        frame=pd.DataFrame({'race_key':['a','a','b','b'],'finish_pos':[1,2,1,2]})
        x=np.array([[1.],[0.],[1.],[0.]])
        strong=fit_offset(x,frame,np.zeros(4),l2=100)
        weak=fit_offset(x,frame,np.zeros(4),l2=1)
        self.assertGreater(weak[0],strong[0]); self.assertGreater(strong[0],0)
        np.testing.assert_allclose(fit_offset(np.zeros((4,1)),frame,np.array([1.,0.,1.,0.])),0)

    def test_enrich_uses_only_previous_days_and_horse_id(self):
        with TemporaryDirectory() as temp:
            base=Path(temp); rows=[]
            for date,pos in [('2021-09-01',2),('2021-09-02',8)]:
                folder=base/(date+'_ShaTin'); folder.mkdir(); card=folder/'09-01 Race 1 排位表.md'
                card.write_text('馬號: 1\n烙號: C123\n',encoding='utf-8')
                (folder/(folder.name+'_全日賽果.json')).write_text('{"1":{"results":[{"horse_no":"1","win_odds":"3.0","running_positions":"'+str(pos)+' 1"}]}}')
                rows.append({'date':date,'race_key':folder.name+'|1','horse_number':1,'raw__source':str(card),'raw__jockey':'J'})
            out,stats=enrich(pd.DataFrame(rows)); self.assertTrue(np.isnan(out.early_position.iloc[0])); self.assertEqual(out.early_position.iloc[1],2); self.assertEqual(stats['odds_rows'],2)

if __name__=='__main__': unittest.main()
