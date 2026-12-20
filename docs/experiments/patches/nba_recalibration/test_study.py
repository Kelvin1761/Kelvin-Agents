import numpy as np
from scipy.special import expit

import study


def test_logistic_fit_recovers_known_relationship():
    rng = np.random.default_rng(719)
    ps = rng.uniform(.1, .9, 30000)
    buffers = rng.uniform(0, 5, len(ps))
    logits = np.log(ps / (1 - ps))
    probs = expit(-.3 + .8 * logits + .15 * np.minimum(buffers, 4))
    outcomes = rng.binomial(1, probs)
    rows = [{'p': float(p), 'buffer': float(b), 'hit': int(y)} for p, b, y in zip(ps, buffers, outcomes)]
    np.testing.assert_allclose(study.fit(rows, True), [-.3, .8, .15], atol=.06)


def test_settlement_cutoff_requires_timezone():
    assert study.before_cutoff({'settled_at': '2026-12-21T23:59:59+11:00'})
    assert not study.before_cutoff({'settled_at': '2026-12-22T00:00:00+11:00'})
    assert not study.before_cutoff({'settled_at': '2026-12-21T23:59:59'})
