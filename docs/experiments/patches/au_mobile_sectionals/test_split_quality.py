import unittest
from split_quality import examine

class SplitQualityTest(unittest.TestCase):
    def test_complete_and_units(self):
        r = {'distance': 800, 'time': 48, 'split': {k: 12 for k in ('600m', '400m', '200m', 'Fnsh')},
             'kmh': {k: 60 for k in ('600m', '400m', '200m', 'Fnsh')}}
        c = examine(r)
        self.assertEqual((c['exact_first_200'], c['exact_last_200'], c['complete_sum_within_0_5s']), (1, 1, 1))
        self.assertEqual(c['exact_middle_200'], 0)
        r['time'] = 40
        self.assertEqual(examine(r)['complete_sum_exceeds_total_0_5s'], 1)
    def test_partial_zero_and_mismatch(self):
        r = {'distance': 850, 'time': 60, 'split': {'600m': 12, '400m': 0, 'Fnsh': 20},
             'kmh': {'600m': 60, '400m': 60, 'Fnsh': 60}}
        c = examine(r)
        self.assertEqual(c['distance_not_multiple_200'], 1)
        self.assertEqual(c['nonpositive_or_invalid_400m'], 1)
        self.assertEqual(c['time_speed_mismatch_Fnsh'], 1)
        self.assertEqual(c['exact_first_200'], 0)
    def test_outside_and_exact_middle(self):
        r = {'distance': 1000, 'time': 70, 'split': {'1000m': 12, '400m': 12},
             'kmh': {'1000m': 60, '400m': 60}}
        c = examine(r)
        self.assertEqual(c['outside_or_partial_1000m'], 1)
        self.assertEqual(c['exact_middle_200'], 1)
