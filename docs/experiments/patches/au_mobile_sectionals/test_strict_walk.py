import copy
from datetime import date, timedelta
import unittest
import numpy as np
from strict_walk import SOURCE_SHA, validate, walk, compare, fit_predict


def fixture(days=6):
    rows=[]
    for d in range(days):
        day=date(2026,8,10)+timedelta(days=d)
        for g in range(4):
            for i in range(5):
                rows.append({'target_day':day.isoformat(),'days_between':1,'event_cluster_id':f'{d*4+g+1:032x}',
                  'prior_source_capture_utc':(day-timedelta(days=1)).isoformat()+'T00:00:00+00:00',
                  'target_outcome_capture_utc':day.isoformat()+'T00:00:00+00:00',
                  'target_verified_finishers':5,'paired_in_target_event':5,
                  'prior_rank':i+1,'prior_relative_time':(i-2)*.01,
                  'prior_first_relative':(i%2)*.02,'prior_middle_relative':(i-2)*.03,
                  'prior_late_relative':((i+g)%3)*.02,
                  'target_top2':i<2,'target_top3':i<3})
    return {'schema':'rq_strict_outcomes_exploratory_v1','source_selection_sha256':SOURCE_SHA,
            'counts':{'paired':len(rows),'target_event_clusters':days*4,'target_days':days},'rows':rows}


class WalkTests(unittest.TestCase):
    def test_dns_requires_explicit_mode_and_keeps_an_independent_output_schema(self):
        source = fixture()
        with self.assertRaises(ValueError):
            walk(source, dns=True)
        strict = walk(source)
        source['schema'] = 'rq_dns_outcomes_v1'
        with self.assertRaises(ValueError):
            walk(source)
        result = walk(source, dns=True)
        self.assertEqual(result['schema'], 'rq_dns_walk_v1')
        self.assertEqual(result['results'], strict['results'])

    def test_daily_walk_arms_same_cohort_and_clusters(self):
        result=walk(fixture())
        self.assertEqual(len(result['results']),10)
        self.assertEqual(result['skipped']['insufficient_training_rows_or_days'],5)
        for row in result['results']:
            self.assertEqual((row['n'],row['clusters'],row['train_rows'],row['train_days']),(20,4,100,5))
            self.assertGreaterEqual(row['sum_brier'],0)
            self.assertGreaterEqual(row['sum_logloss'],0)
        for label in ('target_top2','target_top3'):
            vals=[r for r in result['results'] if r['label']==label]
            self.assertEqual(len({r['comparable_pairs'] for r in vals}),1)
            self.assertEqual(vals[0]['comparable_pairs'],24)

    def test_capture_day_excludes_label_not_yet_available(self):
        data=fixture()
        for row in data['rows'][:20]:
            row['target_outcome_capture_utc']='2026-08-15T00:00:00+00:00'
        self.assertEqual(walk(data)['results'],[])

    def test_wrong_sha_cluster_count_labels_and_dates_rejected(self):
        data=fixture()
        for mutate in (
            lambda d:d.update(source_selection_sha256='bad'),
            lambda d:d['rows'][0].update(paired_in_target_event=4),
            lambda d:d['rows'][0].update(prior_first_relative=float('nan')),
            lambda d:d['rows'][0].update(target_relative_time=float('inf')),
            lambda d:d['rows'][0].update(target_top2=True,target_top3=False),
            lambda d:d['rows'][0].update(prior_source_capture_utc='2026-08-10T00:00:00+00:00'),
            lambda d:d['counts'].update(paired=0),
            lambda d:d['rows'][0].update(days_between=True),
            lambda d:d['rows'][0].update(days_between=1000),
            lambda d:d['rows'][1].update(target_top2=False),
            lambda d:d['rows'][2].update(target_top3=False),
        ):
            changed=copy.deepcopy(data); mutate(changed)
            with self.assertRaises(ValueError): validate(changed)

    def test_same_event_concordance_and_ties(self):
        rows=[{'event_cluster_id':'a','target_top2':True},
              {'event_cluster_id':'a','target_top2':False},
              {'event_cluster_id':'a','target_top2':False},
              {'event_cluster_id':'b','target_top2':False}]
        self.assertEqual(compare(rows,[.5,.5,.3,.1],'target_top2'),(2,1.5))

    def test_train_only_standardization_and_constant_feature(self):
        x=np.array([[1.,0.],[2.,0.],[3.,0.],[4.,0.]])
        y=np.array([0.,0.,1.,1.])
        one,_=fit_predict(x,y,np.array([[3.,0.]]))
        many,_=fit_predict(x,y,np.array([[3.,0.],[10000.,0.]]))
        self.assertAlmostEqual(one[0],many[0])
        self.assertTrue(0 < one[0] < 1)

    def test_missing_baseline_same_cohort(self):
        data=fixture()
        data['rows'][0]['prior_rank']=None
        data['rows'][1]['prior_relative_time']=None
        out=walk(data)
        self.assertEqual(out['complete_cohort_rows'],118)
        self.assertTrue(all(r['train_rows']==98 for r in out['results']))

if __name__=='__main__':unittest.main()


def test_roundoff_limited_newton_step_still_requires_stationarity():
    # A near-converged step can change the floating-point loss by one ulp.
    import numpy as np
    for seed in (7, 50):
        rng=np.random.default_rng(seed)
        train=rng.standard_normal((143,5))
        y=(rng.standard_normal(143)>1).astype(float)
        p,logits=fit_predict(train,y,train)
        x=np.column_stack((np.ones(len(y)),(train-train.mean(axis=0))/train.std(axis=0)))
        beta=np.linalg.lstsq(x,logits,rcond=None)[0]
        grad=x.T@(p-y)+np.r_[0.,beta[1:]]
        assert np.max(np.abs(grad)) <= 1e-8
        assert np.isfinite(logits).all() and ((p>0)&(p<1)).all()
