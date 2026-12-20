from collections import Counter
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prior_outcomes as prior
from strict_outcomes import event_quality, strict_pairs
from test_prior_outcomes import event, obs, tree


class StrictTests(unittest.TestCase):
    def test_complete_unique_top_three(self):
        ok, n, reasons = event_quality(tree())
        self.assertTrue(ok)
        self.assertEqual(n, 3)
        self.assertFalse(reasons)

    def test_other_runner_tied_top_three_rejects_whole_race(self):
        ok, _, reasons = event_quality(tree((1,2,2,4), ('1','2','3','4')))
        self.assertFalse(ok)
        self.assertEqual(reasons['duplicate_rank'], 2)
        self.assertGreater(reasons['top_three_missing_or_tied'], 0)

    def test_unknown_status_is_not_inferred_to_be_scratched(self):
        t = tree((1,2,3,''), ('1','2','3','4'))
        ok, _, reasons = event_quality(t)
        self.assertFalse(ok)
        self.assertEqual(reasons['rank_or_runner_status_unresolved'], 1)
        self.assertIn('rank_sequence_incomplete', reasons)

    def test_bad_finish_and_inverted_order(self):
        t = tree()
        hs = t.findall('./Horses/HorseSummary')
        hs[0].find('FinishTime').set('Time', '0:-1')
        ok, _, reasons = event_quality(t)
        self.assertFalse(ok)
        self.assertEqual(reasons['finish_time_invalid'], 1)
        t = tree()
        t.findall('./Horses/HorseSummary')[0].find('FinishTime').set('Time', '0:55')
        ok, _, reasons = event_quality(t)
        self.assertFalse(ok)
        self.assertEqual(reasons['finish_time_rank_inverted'], 1)

    def test_cluster_and_barrier_preserve_previous_features(self):
        c = Counter()
        old = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        new = obs('2026-11-05','2026-11-06T00:00:00Z',c)
        key = new[0]['event']
        q = {key:(True, 3, Counter())}
        rows = strict_pairs(old+new, q, b'a'*32, Counter())
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({r['event_cluster_id'] for r in rows}), 1)
        self.assertTrue(all(r['target_verified_finishers']==3 for r in rows))
        self.assertTrue(all(r['paired_in_target_event']==3 for r in rows))
        self.assertNotIn('HorseCode', str(rows))
        rows2 = strict_pairs(old+new,q,b'b'*32,Counter())
        self.assertNotEqual(rows[0]['event_cluster_id'],rows2[0]['event_cluster_id'])
        q[key] = (False,3,Counter())
        self.assertEqual(strict_pairs(old+new,q,b'a'*32,Counter()),[])

    def test_time_cutoff_and_adjacent_collision(self):
        c = Counter()
        old = obs('2026-11-01','2026-11-05T00:00:00Z',c)
        new = obs('2026-11-05','2026-11-06T00:00:00Z',c)
        q = {new[0]['event']:(True,3,Counter())}
        self.assertEqual(strict_pairs(old+new,q,b'x'*32,Counter()),[])
        old = obs('2026-11-01','2026-11-02T00:00:00Z',c)
        dup = dict(old[0],event=('other','2026-11-01',2,900))
        self.assertEqual(len(strict_pairs(old+[dup]+new,q,b'x'*32,Counter())),2)

    def test_optional_callback_keeps_exp49_output_identical(self):
        data = b'synthetic zip placeholder'
        sha = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory(dir='/private/tmp') as d:
            root = Path(d)
            metadata = root/'metadata.json'
            metadata.write_text('{}')
            recs = []
            for i in range(118):
                name = f'{i}.zip'
                (root/name).write_bytes(data)
                recs.append({'file':name,'sha256':sha,'captured_at':'2026-11-02T00:00:00Z',
                             'url':f'https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/20261101_{i}.zip'})
            def verified(raw,url,day,counters):
                if url.endswith('_0.zip'):
                    yield event(day),tree()
            with patch.object(prior,'sources',side_effect=lambda _: iter(recs)), patch.object(prior,'verified_events',side_effect=verified):
                baseline = prior.collect(metadata,root)
                seen = []
                with_callback = prior.collect(metadata,root,event_callback=lambda *args: seen.append(args[0]['date']))
            self.assertEqual(baseline,with_callback)
            self.assertEqual(seen,['2026-11-01'])

if __name__ == '__main__':
    unittest.main()
