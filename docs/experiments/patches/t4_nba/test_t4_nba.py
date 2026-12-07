import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent

def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + '.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

b = module('build_dataset')

class DatasetTests(unittest.TestCase):
    def test_split_and_cutoff(self):
        paths = [Path(f'2026-11-{d:02}.jsonl') for d in range(1, 11)]
        dev, hold = b.split_days(paths)
        self.assertEqual(dev[-1], '2026-11-08'); self.assertEqual(len(hold), 2)
        self.assertTrue(b.prior_holdout('2026-11-15'))
        self.assertTrue(b.prior_holdout('2026-11-01'))
        self.assertFalse(b.prior_holdout('2026-11-25'))
        r = {'snapshot_created_at':'2026-11-07T20:59:59+11:00', 'tip_off':'2026-11-08T12:00:00+11:00', 'post_tip':False}
        self.assertTrue(b.is_pretip(r, '2026-11-08', 'snapshot_created_at'))
        r['snapshot_created_at'] = '2026-11-07T21:00:01+11:00'
        self.assertFalse(b.is_pretip(r, '2026-11-08', 'snapshot_created_at'))

    def test_verified_snapshot_settlement_and_two_way(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); day='2026-11-08'; sid='s1'; tag='A_B'
            folder=root/f'{day} NBA Analysis'/'_prediction_snapshots'/sid; folder.mkdir(parents=True)
            base={'game_tag':tag,'player':'Player','market':'pts','line':20.0,'side':'over','target_date':day}
            probs={'p_c':.6,'p_s':.7,'p_ms':.65,'p_final':.65,'p_s2':.68}
            name=f'Game_{tag}_Full_Analysis.md.market_legs.json'; raw=json.dumps({'legs':[{**base,**probs}]}).encode(); (folder/name).write_bytes(raw)
            (folder/'manifest.json').write_text(json.dumps({'created_at':'2026-11-07T20:59:00+11:00','files':[{'name':name,'sha256':hashlib.sha256(raw).hexdigest()}]}))
            timing={'post_tip':False,'tip_off':'2026-11-08T12:00:00+11:00','recorded_at':'2026-11-07T20:59:00+11:00'}
            obs={**base,**probs,**timing,'row_type':'model_obs','snapshot_id':sid,'snapshot_created_at':timing['recorded_at']}
            price={**base,**timing,'row_type':'price_obs','captured_at':timing['recorded_at'],'price_source':'ou_two_way','price':2.,'complement_price':1.5}
            settled={**base,'row_type':'settlement','outcome':'hit','actual':22,'settled_at':'2026-11-08T05:00:00+00:00','results_sha256':'a'*64}
            path=root/f'{day}.jsonl'; path.write_text('\n'.join(map(json.dumps,[obs,price,settled])))
            rows=b.build_day(path,root); self.assertEqual(len(rows),1); self.assertAlmostEqual(rows[0]['market_fair'],3/7); self.assertEqual(rows[0]['label'],1)
            (folder/name).write_text('{}'); self.assertEqual(b.build_day(path,root),[])
            obs['snapshot_created_at']='2026-11-07T21:01:00+11:00'; path.write_text('\n'.join(map(json.dumps,[obs,price,settled]))); self.assertEqual(b.build_day(path,root),[])

class TrainingTests(unittest.TestCase):
    def test_folds_bootstrap_and_feature_exclusion(self):
        try:
            t=module('train_nba'); import pandas as pd
        except ImportError as e: self.skipTest(str(e))
        frame=pd.DataFrame({'date':['2026-10-01','2026-11-01','2026-11-02','2026-12-01']})
        f=list(t.folds(frame)); self.assertEqual(len(f),2); self.assertEqual(list(f[0][1]),[0])
        self.assertEqual(t.bootstrap([1,0],[.7,.3],[.7,.3],['a','b']), [0,0])
        for col in ('market_fair','p_c','p_ms','p_final','label','price'): self.assertNotIn(col,t.FEATURES)
        metrics=t.metrics(pd.DataFrame({'date':['a','b'],'label':[1,0],'market_fair':[.5,.5]}),[.7,.3])
        self.assertEqual(metrics['n'],2); self.assertLess(metrics['paired_market']['delta_log_loss'],0)

if __name__=='__main__': unittest.main()
