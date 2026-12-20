import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'au_mobile_sectionals'))
from test_rq_split_quality import horse
from geometry import intervals, tail_consistency

class GeometryTest(unittest.TestCase):
    def test_actual_first_length_and_tail(self):
        x = intervals(horse([100,300,500,700,900], [6,12,12,12,12], 54))
        self.assertEqual([i['length_m'] for i in x], [100,200,200,200,200])
        self.assertEqual(x[0]['speed_m_per_s'], 100/6)
        self.assertEqual(tail_consistency(x, None), 'unknown')
        self.assertEqual(tail_consistency(x, 24.02), 'consistent')
        self.assertEqual(tail_consistency(x, 24.03), 'inconsistent')
    def test_missing_or_gap_never_imputed(self):
        self.assertIsNone(intervals(horse([100,300,500,800,1000],[6,12,12,12,12],54)))
        self.assertEqual(tail_consistency([], 24), 'unknown')
