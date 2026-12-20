from collections import Counter
import itertools
import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_marker import First, credit, scores
from marker_resample import exact_multiplicities, check


@pytest.mark.parametrize("n", [2, 3, 4, 5, 6])
def test_probabilities_match_literal_small_enumeration(n):
    w, m = exact_multiplicities(n)
    expected = Counter(tuple(q.count(i) for i in range(n)) for q in itertools.product(range(n), repeat=n))
    assert len(w) == math.comb(2*n-1, n-1)
    assert dict(zip(map(tuple, w), m.tolist())) == expected


def test_order_split_and_tie():
    assert credit(0, .2) == credit(.03, -.00000001) == .5
    assert scores([(150, 750, 20, 21, 11), (150, 750, 21, 20, 12)]) == (0., 1., 0.)
    assert scores([(150, 750, 22, 21, 13), (150, 750, 22, 21, 12)]) == (.5, .5, .5)
    with pytest.raises(ValueError):
        scores([(150, 750, 20, 20, 12), (200, 750, 22, 22, 13)])


def test_missing_data_and_overly_small_upload_rejected():
    with pytest.raises(ValueError):
        First().compute()
    with pytest.raises(ValueError, match='cluster size'):
        check([[1, 0, 0, 0]*4 for _ in range(13)])
    with pytest.raises(ValueError, match='sum'):
        check([[3, 1, 2, 4]*4 for _ in range(13)])
    with pytest.raises(ValueError):
        exact_multiplicities(14)
