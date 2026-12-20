import hashlib
import json

import pytest
import preview_blocks as job


def pin(rows):
    return hashlib.sha256(json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def sample():
    return [[1, 4.0, 2.0, 1, 4.0, 1.0] * 3 for _ in range(231)]


def test_validation():
    rows = sample()
    assert job.validate(rows, pin(rows)) == [231] * 6
    with pytest.raises(ValueError):
        job.validate(rows, '0' * 64)
    rows[0][0] = True
    with pytest.raises(ValueError):
        job.validate(rows, pin(rows))
    rows = sample()
    rows[0][4] = 3
    with pytest.raises(ValueError):
        job.validate(rows, pin(rows))


def test_constant_data_reference_and_circular_partial():
    pytest.importorskip('torch')
    rows = sample()
    expected = job.reference(rows, list(range(231)))
    result = job.interval(rows, pin(rows), device='cpu', draws=32, batch_size=8)
    assert result['point'] == pytest.approx(expected)
    for size in ('1', '8'):
        for arm, item in enumerate(result['intervals'][size]):
            assert item['empty'] == 0
            assert item['quantiles'] == pytest.approx([expected[arm]] * 5)
    assert result == job.interval(rows, pin(rows), device='cpu', draws=32, batch_size=8)


def test_large_finite_returns():
    pytest.importorskip('torch')
    rows = sample()
    for row in rows:
        for k in range(6):
            row[3*k+1] = 1e300
            row[3*k+2] = 0.0
    out = job.interval(rows, pin(rows), device='cpu', draws=8, batch_size=4)
    assert out['point'] == pytest.approx([1e300] * 6)
