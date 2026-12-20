import numpy as np
import pytest
import stability as s


def synthetic_rows():
    # 14 * 29 + 72 * 28 = 2422; values are synthetic paired daily sums.
    rows = []
    for i in range(86):
        n = 29 if i < 14 else 28
        rows.append([0., 0., .1, .1, 0., 1, 0, n])
    return rows


def test_original_contract_and_projection():
    rows = synthetic_rows()
    result = s._project(rows)
    assert result.shape == (86, 5) and tuple(s.SEGMENTS) == (28, 29, 29)
    assert np.all(result[0] == [.1, .1, 1, 0, 29])
    bad = synthetic_rows(); bad[0][-1] += 1
    with pytest.raises(ValueError): s._project(bad)
    bad = synthetic_rows(); bad[0][0] = 9
    with pytest.raises(ValueError): s._project(bad)


def test_divides_by_race_denominators_and_late_difference():
    groups = [np.array([[2, 4, 1, 0, 2], [3, 6, 0, 1, 3]], dtype=float),
              np.array([[4, 8, 1, 0, 4]], dtype=float),
              np.array([[8, 4, 2, 1, 4], [1, 2, 0, 1, 1]], dtype=float)]
    result = s.compute_from_indices(groups, [np.array([[0, 1]]), np.array([[0]]), np.array([[0, 1]])])[0]
    assert np.allclose(result[:4], [1, 2, .2, .2])
    assert np.allclose(result[8:12], [1.8, 1.2, .4, .4])
    assert np.allclose(result[12:16], [.8, -.8, .2, .2])
    # Unweighted average of daily ratios is 1.5, not the correct 1.8.
    assert result[8] != pytest.approx((8 / 4 + 1 / 1) / 2)


def test_circular_blocks_wrap_within_each_period_and_truncate():
    ix = s.index_blocks_numpy(np.random.default_rng(7), n=5, draws=10, block=7)
    assert ix.shape == (10, 5) and np.all((0 <= ix) & (ix < 5))
    assert np.all((np.diff(ix, axis=1) % 5) == 1)
    singles = s.index_blocks_numpy(np.random.default_rng(7), n=3, draws=12, block=1)
    assert singles.shape == (12, 3) and np.all((0 <= singles) & (singles < 3))


def test_reference_reproducible_and_pairing_keeps_linear_identity():
    rows = np.array([[i + 1., 2 * (i + 1.), 0., 0., i + 2.] for i in range(9)])
    a = s.reference(rows, sizes=(3, 3, 3), draws=50, block=2, seed=37)
    b = s.reference(rows, sizes=(3, 3, 3), draws=50, block=2, seed=37)
    assert a.shape == (50, 16) and np.array_equal(a, b)
    for start in (0, 4, 8, 12):
        assert np.allclose(a[:, start + 1], 2 * a[:, start])
    assert np.allclose(a[:, 12:16], a[:, 8:12] - a[:, :4])


def test_invalid_indices_and_zero_denominator_rejected():
    groups = [np.ones((2, 5)) for _ in range(3)]
    for indices in ([np.array([[0, 2]])] * 3, [np.array([[0., 1.]])] * 3,
                    [np.array([[0, 1]])] * 2):
        with pytest.raises(ValueError): s.compute_from_indices(groups, indices)
    groups[0][:, -1] = 0
    with pytest.raises(ValueError): s.compute_from_indices(groups, [np.array([[0, 1]])] * 3)


def test_family_bounds_and_period_count_are_prespecified():
    assert s.LEVELS == (.025/16, .025, .5, .975, 1-.025/16)
    assert s.COLUMN_INDEX == (2, 3, 5, 6)
    assert s.DRAWS == 524288
    assert sum(s.SEGMENTS) == 86
    with pytest.raises(ValueError): s._groups(np.zeros((9, 5)), (3, 3, 2))
