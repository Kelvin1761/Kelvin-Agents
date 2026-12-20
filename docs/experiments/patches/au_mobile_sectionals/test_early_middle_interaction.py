import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import strict_walk as w
import early_middle_interaction as mod
from test_strict_walk import fixture

CAP='b'*64


def data(days=7):
    obj=fixture(days)
    obj['schema']='rq_dns_outcomes_v1'
    obj['selection_capture_sha256']=CAP
    obj['capture_digest_status']='measured_unverified'
    return obj


class InteractionTests(unittest.TestCase):
    def test_baseline_exactly_reuses_exp55(self):
        d=data()
        got=mod.run(d,CAP)
        reference=w.walk(d,dns=True)
        expected={(r['target_day'],r['label']):r for r in reference['results'] if r['arm']=='all_three'}
        baseline=[r for r in got['results'] if r['arm']=='all_three']
        self.assertEqual(len(baseline),4)
        for r in baseline:
            old=expected[(r['target_day'],r['label'])]
            for key in ('n','clusters','train_rows','train_days','sum_brier','sum_logloss','comparable_pairs','concordant_pairs'):
                self.assertEqual(r[key],old[key])
        self.assertEqual(len(got['results']),8)

    def test_test_set_does_not_change_training_center_or_fit(self):
        d=data();rows=d['rows']
        train=[r for r in rows if r['target_day']<'2026-08-15']
        test=[r for r in rows if r['target_day']=='2026-08-15']
        original=mod.design(train,test)
        changed=copy.deepcopy(test)
        for row in changed: row['prior_first_relative']+=10
        other=mod.design(train,changed)
        np.testing.assert_array_equal(original[0],other[0])
        np.testing.assert_array_equal(original[2],other[2])
        y=np.asarray([r['target_top2'] for r in train],dtype=float)
        _,prior_logits=w.fit_predict(original[2],y,original[3])
        extended=np.vstack([original[3],other[3]])
        _,joined_logits=w.fit_predict(original[2],y,extended)
        np.testing.assert_allclose(prior_logits,joined_logits[:len(test)])

    def test_later_labels_and_future_records_do_not_affect_earlier_day(self):
        d=data();before=mod.run(d,CAP)
        changed=copy.deepcopy(d)
        final=[r for r in changed['rows'] if r['target_day']=='2026-08-16']
        groups={r['event_cluster_id'] for r in final}
        for group in groups:
            members=[r for r in final if r['event_cluster_id']==group]
            labels=[(r['target_top2'],r['target_top3']) for r in members][::-1]
            for row,(top2,top3) in zip(members,labels):
                row['target_top2'],row['target_top3']=top2,top3
                row['prior_first_relative']+=10
        after=mod.run(changed,CAP)
        one=lambda obj:[r for r in obj['results'] if r['target_day']=='2026-08-15']
        self.assertEqual(one(before),one(after))

    def test_capture_and_schema_guard(self):
        d=data()
        for cap in ('B'*64,'a'*64,None):
            with self.assertRaises(ValueError):mod.run(d,cap)
        changed=copy.deepcopy(d);changed['schema']='rq_strict_outcomes_exploratory_v1'
        with self.assertRaises(ValueError):mod.run(changed,CAP)
        changed=copy.deepcopy(d);changed['capture_digest_status']='trusted'
        with self.assertRaises(ValueError):mod.run(changed,CAP)

    def test_train_constant_interaction_identical_arms(self):
        d=data(6)
        for row in d['rows']:row['prior_first_relative']=0.
        out=mod.run(d,CAP)
        for label in w.LABELS:
            b=[r for r in out['results'] if r['label']==label and r['arm']=='all_three'][0]
            x=[r for r in out['results'] if r['label']==label and r['arm']=='first_middle_interaction'][0]
            self.assertTrue(x['interaction_constant_train'])
            self.assertAlmostEqual(b['sum_brier'],x['sum_brier'])
            self.assertAlmostEqual(b['sum_logloss'],x['sum_logloss'])

    def test_late_label_capture_restricts_training_and_cli_failure_has_no_output(self):
        d=data(6)
        for row in d['rows']:
            if row['target_day']=='2026-08-10':row['target_outcome_capture_utc']='2026-08-15T00:00:00Z'
        self.assertEqual(mod.run(d,CAP)['results'],[])
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            source=Path(td)/'input.json';output=Path(td)/'out.json'
            source.write_text(json.dumps(data(6)))
            argv=['interaction','--input',str(source),'--expect-capture-sha256','c'*64,'--out',str(output)]
            with patch.object(sys,'argv',argv):
                with self.assertRaises(ValueError):mod.main()
            self.assertFalse(output.exists())

    def test_fit_failure_aborts_and_missing_baseline_uses_same_cohort(self):
        d=data(6)
        d['rows'][0]['prior_rank']=None
        result=mod.run(d,CAP)
        self.assertEqual(result['complete_cohort_rows'],119)
        for label in w.LABELS:
            pair=[r for r in result['results'] if r['label']==label]
            self.assertEqual(len(pair),2)
            self.assertEqual(pair[0]['n'],pair[1]['n'])
            self.assertEqual(pair[0]['train_rows'],pair[1]['train_rows'])
        with patch.object(w,'fit_predict',side_effect=ValueError('no convergence')):
            with self.assertRaisesRegex(ValueError,'no convergence'):mod.run(d,CAP)

if __name__=='__main__':unittest.main()
