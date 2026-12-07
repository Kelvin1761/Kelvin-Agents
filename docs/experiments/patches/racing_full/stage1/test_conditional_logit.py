import unittest

import numpy as np

from conditional_logit import check_asof, check_snapshot, fit, preceding_dates, softmax, top3_probability


class TestConditionalLogit(unittest.TestCase):
    def test_softmax_by_race_and_shift(self):
        for scores in ([1000, 999, -1000], [0, 0], [-1, 4, 2, 3]):
            p = softmax(scores)
            self.assertAlmostEqual(float(p.sum()), 1.0)
            np.testing.assert_allclose(p, softmax(np.array(scores) + 100))

    def test_fit_learns_winner_signal(self):
        races = [(np.array([[1.0], [0.0], [-1.0]]), 0)] * 20
        beta = fit(races)
        self.assertGreater(beta[0], 0)
        self.assertGreater(softmax(races[0][0] @ beta)[0], 1 / 3)

    def test_pl_top3_probabilities(self):
        q = top3_probability([0, 0, 0, 0])
        np.testing.assert_allclose(q, [0.75] * 4)
        q = top3_probability([1000, 1, 0, -1, -1000])
        self.assertAlmostEqual(float(q.sum()), 3.0)
        self.assertTrue(np.all((q >= 0) & (q <= 1 + 1e-12)))

    def test_training_strictly_precedes_test(self):
        preceding_dates(["2021-01-01", "2021-01-02"], ["2021-01-03"])
        for dates in (["2021-01-02"], ["2021-01-01"]):
            with self.assertRaises(ValueError):
                preceding_dates(["2021-01-02"], dates)

    def test_history_asof_rejects_missing_and_same_or_future_day(self):
        check_asof("2024-01-05", [{"event_date": "2024-01-01", "available_date": "2024-01-04"}])
        for obs in ({"event_date": "2024-01-01"},
                    {"event_date": "2024-01-05", "available_date": "2024-01-04"},
                    {"event_date": "2024-01-01", "available_date": "2024-01-06"}):
            with self.assertRaises(ValueError):
                check_asof("2024-01-05", [obs])

    def test_snapshot_needs_cutoff_and_timezone(self):
        check_snapshot("2024-01-05T12:00:00+08:00", "2024-01-05T11:00:00+08:00")
        for value in ("2024-01-05T12:00:01+08:00", "2024-01-05T11:00:00", None):
            with self.assertRaises(ValueError):
                check_snapshot("2024-01-05T12:00:00+08:00", value)


if __name__ == "__main__":
    unittest.main()
