"""Synthetic counterexamples: passing tests document current behavior, not approval."""
from collections import Counter
import copy
import hashlib
from pathlib import Path
import tempfile
from datetime import date
import unittest
from unittest.mock import patch
import numpy as np

from prior_outcomes import captured_at, event_observations, build_pairs
from strict_outcomes import strict_pairs
from strict_walk import validate, capture_day, fit_predict
from test_strict_walk import fixture
from test_dns_outcomes import finished_tree, mark_dns
from test_prior_outcomes import event
import prior_outcomes


class AuditTests(unittest.TestCase):
    def test_full_cluster_wrong_label_totals_rejected(self):
        data=fixture()
        for row in data['rows'][:5]:
            row['target_top2']=False;row['target_top3']=False
        with self.assertRaises(ValueError): validate(data)

    def test_missing_or_inconsistent_prior_event_day_rejected(self):
        data=fixture()
        for row in data['rows']:
            row['days_between']=1
            row['prior_source_capture_utc']='2026-08-01T00:00:00+00:00'
        with self.assertRaises(ValueError): validate(data)
        correct=fixture()
        correct['rows'][0].pop('days_between')
        with self.assertRaises(ValueError): validate(correct)

    def test_sydney_day_across_utc_midnight_and_naive_rejected(self):
        self.assertEqual(capture_day('2026-11-01T14:00:00Z'),date(2026,11,2))
        with self.assertRaises(ValueError):capture_day('2026-11-01T14:00:00')

    def test_dns_zero_time_cannot_affect_prior_baseline_or_stage(self):
        root=finished_tree()
        hs=root.findall('./Horses/HorseSummary');mark_dns(hs[3])
        for i,h in enumerate(hs[:3],1):h.set('FinalRank',str(i))
        c=Counter();records=event_observations(event('2026-11-01'),root,captured_at('2026-11-02T00:00:00Z'),c)
        eligible=[r for r in records if r['code']!='4']
        root.find('./Horses').remove(hs[3])
        trimmed=event_observations(event('2026-11-01'),root,captured_at('2026-11-02T00:00:00Z'),Counter())
        self.assertEqual(eligible,trimmed)
        self.assertIsNone(records[3]['outcome'])
        self.assertIsNone(records[3]['stage'])

    def test_logistic_intercept_unpenalized_and_solve_failure_stops(self):
        x=np.zeros((10,1));y=np.array([1.,1.,1.]+[0.]*7)
        p,_=fit_predict(x,y,np.zeros((1,1)))
        self.assertAlmostEqual(p[0],.3,places=8)
        with patch('numpy.linalg.solve',side_effect=np.linalg.LinAlgError('synthetic')):
            with self.assertRaisesRegex(ValueError,'singular'): fit_predict(x,y,np.zeros((1,1)))

    def test_strict_pairs_validates_target_but_not_prior_event_quality(self):
        from test_prior_outcomes import obs
        c=Counter()
        old=obs('2026-11-01','2026-11-02T00:00:00Z',c)
        new=obs('2026-11-05','2026-11-06T00:00:00Z',c)
        quality={old[0]['event']:(False,3,Counter()),new[0]['event']:(True,3,Counter())}
        self.assertEqual(len(strict_pairs(old+new,quality,b'a'*32,Counter())),3)
        # EXP-55 has a separate callback that nulls records from rejected prior events.

    def test_selection_sha_does_not_seal_capture_metadata(self):
        raw=b'synthetic'; digest=hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
            root=Path(td); metadata=root/'meta'; metadata.write_text('{}')
            entries=[]
            for i in range(118):
                name=f'{i}.zip'; (root/name).write_bytes(raw)
                entries.append({'file':name,'sha256':digest,'captured_at':'2026-11-02T00:00:00Z',
                    'url':f'https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/20261101_{i}.zip'})
            def fake_events(raw,url,day,c):
                if url.endswith('_0.zip'): yield event(day), finished_tree()
            with patch.object(prior_outcomes,'sources',side_effect=lambda _:iter(entries)), patch.object(prior_outcomes,'verified_events',side_effect=fake_events):
                a=[]; before=prior_outcomes.collect(metadata,root,event_callback=lambda e,t,c:a.append(c))
                entries[0]['captured_at']='2026-11-03T00:00:00Z'
                b=[]; after=prior_outcomes.collect(metadata,root,event_callback=lambda e,t,c:b.append(c))
            self.assertNotEqual(a,b)
            self.assertEqual(before['source_selection_sha256'],after['source_selection_sha256'])

if __name__=='__main__':unittest.main()
