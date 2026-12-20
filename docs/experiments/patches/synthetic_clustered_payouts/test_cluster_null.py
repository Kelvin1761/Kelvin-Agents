from collections import Counter
from fractions import Fraction
import importlib.util
from itertools import product
import math
from pathlib import Path

import numpy as np
import pytest


def load(script):
    spec = importlib.util.spec_from_file_location('cluster_' + script,Path(__file__).with_name(script+'.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ref, experiment = load("check_cpu"), load("synthetic")


@pytest.mark.parametrize("price,common", [(2,0), (5,10), (20,35), (2,100)])
def test_independent_enumeration(price, common):
    n, m = 2, 3
    p, r = Fraction(1, price), Fraction(common, 100)
    day = Counter()
    for values in product((0,1),repeat=m):
        likelihood = math.prod(p if v else 1-p for v in values)
        day[sum(values)] += (1-r)*likelihood
    day[m] += r*p
    day[0] += r*(1-p)
    dist = Counter()
    for a,b in product(day, repeat=n):
        dist[a+b] += day[a]*day[b]
    result = experiment.law(price, common, days=n, width=m)
    assert [Fraction(v,sum(result)) for v in result] == [dist[k] for k in range(n*m+1)]
    assert np.allclose(ref.mixture(price,common,n,m), np.array([float(dist[k]) for k in range(n*m+1)]))
    for level in (1, 5, 20, 50):
        k = experiment.threshold(result,level)
        assert sum(dist[i] for i in range(k,n*m+1)) <= Fraction(level,100)
        assert sum(dist[i] for i in range(k-1,n*m+1)) > Fraction(level,100)


def test_sign_flip_counts_ties_and_add_one():
    signs = np.array([[1, 1, -1], [1, -1, -1]])
    class TorchShape(np.ndarray):
        def sum(self, axis, keepdim=False):
            return np.asarray(self).sum(axis, keepdims=keepdim)
    data = np.array([[[1, -1],[1,1],[0,0]]]).view(TorchShape)
    assert experiment.flips(data,signs).tolist() == [[4,2,4]]


def test_variance_matches_shared_indicator():
    for price, common in product(experiment.PRICES,experiment.COMMON):
        p = 1/price
        x = np.arange(513)
        law = ref.mixture(price,common)
        assert np.dot(law, (x-512*p)**2) == pytest.approx(512*p*(1-p)*(1+7*common/100))


def test_validation_detects_missing_cases_and_wrong_sizes():
    inp = dict(copies=131072,draws=4095,batch=256,rows=[])
    with pytest.raises(AssertionError):
        ref.validate(inp)
    with pytest.raises(AssertionError):
        ref.validate({**inp,"draws":128})
