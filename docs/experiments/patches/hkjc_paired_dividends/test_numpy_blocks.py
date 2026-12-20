import copy
import hashlib
import json

import numpy as np
import pytest

import numpy_blocks as cpu


def sample():
    rows = [[1, float(i), 3, 1, float(i), 2] * 3 for i in range(231)]
    sha = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    return rows, sha


def test_circular_tail():
    # For 9 days, retain all of the first block but only the first day of the second.
    counts = cpu._counts(np.array([[8, 5], [0, 8]]), 9, 8)
    assert counts.tolist() == [[1, 1, 1, 1, 1, 2, 1, 0, 1], [1] * 9]


def test_point_matched_pairs_and_partial_batch():
    rows, digest = sample()
    report = cpu.interval(rows, digest, draws=29, seed=254, batch_size=8)
    assert report["point"] == pytest.approx([112, 113]*3)
    assert report == cpu.interval(rows, digest, draws=29, seed=254, batch_size=29)
    for arms in report["intervals"].values():
        assert arms[2:] == arms[:4]
        assert arms[0]["empty"] == 0
        assert np.subtract(arms[1]["quantiles"], arms[0]["quantiles"]) == pytest.approx(np.ones(5))
    with pytest.raises(ValueError, match="digest"):
        cpu.interval(rows, "0"*64, draws=16)


def test_discrepancy_uses_all_contrasts():
    left = cpu.interval(*sample(), draws=30)
    right = copy.deepcopy(left)
    with pytest.raises(ValueError, match="independently"):
        cpu.discrepancy(left, right)
    right["seed"] += 1
    right["intervals"]["8"][-1]["quantiles"][-1] += 1
    assert cpu.discrepancy(left, right) == pytest.approx({"1": 0, "8": 1})
    right["intervals"]["8"][2]["empty"] = 1
    with pytest.raises(ValueError, match="empty"):
        cpu.discrepancy(left, right)
