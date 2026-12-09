import unittest
import numpy as np
import pandas as pd
from conditional_logit import top3_probability
from hkjc_r3 import ptop3, train_cl, transform


class ExperimentTests(unittest.TestCase):
    def test_top3_matches_reference(self):
        for scores in ([0, 1, -1, .2], [3, -2, 1, .4, 0, .1]):
            np.testing.assert_allclose(ptop3(np.array(scores)), top3_probability(scores), atol=1e-12)

    def test_fold_preprocessing_uses_training_only(self):
        train = pd.DataFrame({'x': [1., 3., np.nan]})
        test = pd.DataFrame({'x': [100., np.nan]})
        a, b = transform(train, test)
        self.assertAlmostEqual(b[1, 0], 0.)
        self.assertEqual(b[1, 1], a[2, 1])

    def test_fit_respects_grouped_winners(self):
        frame = pd.DataFrame({'race_key': ['a', 'a', 'b', 'b'], 'finish_pos': [1, 2, 1, 2]})
        x = np.array([[1.], [0.], [2.], [0.]])
        self.assertGreater(train_cl(x, frame)[0], 0)

if __name__ == '__main__':
    unittest.main()
