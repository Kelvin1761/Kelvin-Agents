import unittest
from test_rq_split_quality import horse
from rq_split_history import stage_metrics, relative_field, available_before

class HistoryTest(unittest.TestCase):
    def test_actual_lengths_and_weighted_middle(self):
        h = horse([100,300,500,700,900], [6,10,20,10,12], 58)
        first, middle, last = stage_metrics(h)
        self.assertAlmostEqual(first, 100/6)
        self.assertAlmostEqual(middle, 600/40)
        self.assertAlmostEqual(last, 200/12)
    def test_gap_rejected(self):
        self.assertIsNone(stage_metrics(horse([100,300,600,700,900], [6,10,20,10,12], 58)))
    def test_collision_excluded(self):
        hs = [horse([100,300,500,700,900], [6,12,12,12,12], 54) for _ in range(5)]
        for h, name in zip(hs, ['A','A','B','C','D']):
            h.attrib['Name'] = name
        rows = relative_field(hs)
        self.assertEqual({r[0] for r in rows}, {'b','c','d'})
        self.assertTrue(all(all(abs(x) < 1e-9 for x in r[2]) for r in rows))

    def test_strict_capture_and_event_cutoff(self):
        day = '2026-11-10'
        self.assertTrue(available_before(('2026-11-01', '2026-11-09'), day))
        self.assertFalse(available_before(('2026-11-01', '2026-11-10'), day))
        self.assertFalse(available_before(('2026-11-10', '2026-11-09'), day))
        self.assertFalse(available_before(('2026-11-05', '2026-11-04'), day))
        self.assertFalse(available_before(('2026-11-01', None), day))

    def test_verified_identity_needs_seal_scope_code_and_time(self):
        from datetime import datetime, timezone, timedelta
        from rq_split_history import verified_identity
        now = datetime(2026, 11, 10, tzinfo=timezone.utc)
        kwargs = {'seal_verified': True, 'scope_verified': True}
        self.assertTrue(verified_identity('RQ1', 'RQ1', now - timedelta(seconds=1), now, **kwargs))
        self.assertFalse(verified_identity('RQ1', 'RQ2', now - timedelta(seconds=1), now, **kwargs))
        self.assertFalse(verified_identity('RQ1', 'RQ1', now, now, **kwargs))
        self.assertFalse(verified_identity('RQ1', 'RQ1', now.replace(tzinfo=None), now, **kwargs))
        self.assertFalse(verified_identity('RQ1', 'RQ1', now - timedelta(seconds=1), now, seal_verified=False, scope_verified=True))
        self.assertFalse(verified_identity('RQ1', 'RQ1', now - timedelta(seconds=1), now, seal_verified=True, scope_verified=False))
