import unittest

import numpy as np
import pandas as pd

from asof_rates import add_asof_rates


class AsOfRatesTests(unittest.TestCase):
    def test_same_day_isolation_and_future_append_invariance(self):
        df = pd.DataFrame({"date": ["2024-01-01", "2024-01-02", "2024-01-02"],
                           "finish_pos": [1, 8, 1], "jockey": ["A", "A", "A"]})
        a = add_asof_rates(df, {"jt_rate": ["jockey"]})
        self.assertAlmostEqual(a.jt_rate.iloc[0], .25)
        self.assertEqual(a.jt_rate.iloc[1], a.jt_rate.iloc[2])
        later = pd.concat([df, pd.DataFrame({"date": ["2024-01-03"],
                                            "finish_pos": [8], "jockey": ["A"]})])
        b = add_asof_rates(later, {"jt_rate": ["jockey"]})
        np.testing.assert_allclose(a.jt_rate, b.jt_rate.iloc[:3])

    def test_missing_categories_and_bad_input(self):
        df = pd.DataFrame({"date": ["2024-01-01", "2024-01-02"],
                           "finish_pos": [1, 4], "jockey": [None, "-"]})
        self.assertTrue(add_asof_rates(df, {"r": ["jockey"]}).r.isna().all())
        df.loc[0, "date"] = None
        with self.assertRaises(ValueError):
            add_asof_rates(df, {"r": ["jockey"]})


if __name__ == "__main__":
    unittest.main()
