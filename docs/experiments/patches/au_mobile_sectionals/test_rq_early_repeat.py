import unittest
from rq_early_repeat import pairs, describe


def row(day, capture, track='track', dist=1200, first=200, code='x', event=1, val=0):
    return {'day': day, 'capture_day': capture, 'track': track, 'distance': dist,
            'first_length': first, 'code': code, 'event': (event,), 'values': (val,val,val)}

class RepeatTest(unittest.TestCase):
    def test_strict_cutoff_and_matching(self):
        old = row('2026-11-01','2026-11-02')
        new = row('2026-11-03',None)
        self.assertEqual(len(pairs([old,new])[0]), 1)
        old['capture_day'] = '2026-11-03'
        self.assertEqual(len(pairs([old,new])[0]), 0)
        old['capture_day'] = '2026-10-31'
        self.assertEqual(len(pairs([old,new])[0]), 0)
        old['capture_day'] = '2026-11-02'
        for changed in (row('2026-11-03',None,track='other'), row('2026-11-03',None,dist=1400), row('2026-11-03',None,first=100)):
            self.assertEqual(len(pairs([old,changed])[0]), 0)
    def test_duplicate_same_day_and_empty(self):
        a = row('2026-11-01','2026-11-02')
        b = row('2026-11-03',None)
        d = row('2026-11-03',None,event=2)
        self.assertEqual(len(pairs([a,b,d])[0]), 0)
        self.assertIsNone(describe([])['first']['correlation'])
    def test_descriptive(self):
        ps = [(str(i), row('2026-11-01','2026-11-02',val=i), row('2026-11-03',None,val=i+1)) for i in (0,1,2)]
        self.assertAlmostEqual(describe(ps)['first']['correlation'], 1)
        self.assertEqual(describe(ps)['first']['mean_absolute_difference'], 1)
