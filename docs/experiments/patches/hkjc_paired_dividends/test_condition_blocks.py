import hashlib
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import condition_blocks as mod


def digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def test_validate_width_and_reject_bad_values():
    for width in (3, 6, 18):
        rows = [[1, 2, 1] * (width // 3) for _ in range(15)]
        assert mod.validate(rows, digest(rows))['totals'] == [15] * (width // 3)
    for row in ([True, 1, 1], [0, 1, 0], [13, 1, 0], [1, -1, 0], [1, 'x', 0]):
        rows = [row] * 15
        with pytest.raises(ValueError):
            mod.validate(rows, digest(rows))
    rows = [[1, 1, 1] for _ in range(15)]
    with pytest.raises(ValueError):
        mod.validate(rows, '0' * 64)
    with pytest.raises(ValueError):
        mod.validate(rows[:-1], digest(rows[:-1]))


def test_reference_handles_empty_and_arbitrary_shared_indices():
    rows = [[1, 2, 1, 0, 0, 0], [0, 0, 0, 2, 1, 3]]
    assert mod.reference(rows, [0, 1, 0]) == [1, -1]
    assert mod.reference(rows, [0]) == [1, None]


def test_cpu_determinism_and_nondivisible_blocks():
    pytest.importorskip('torch')
    rows = [[1, 2, 1, 1, 5, 3] for _ in range(17)]
    result = mod.interval(rows, digest(rows), device='cpu', draws=100, batch_size=37)
    assert result == mod.interval(rows, digest(rows), device='cpu', draws=100, batch_size=37)
    assert result['point'] == pytest.approx([1, 2])
    for size in ('1', '8'):
        assert [x['empty'] for x in result['intervals'][size]] == [0, 0]
        assert result['intervals'][size][0]['quantiles'] == pytest.approx([1] * 5)
        assert result['intervals'][size][1]['quantiles'] == pytest.approx([2] * 5)

def test_individual_starts_are_not_race_counts():
    rows = [[14, 5., 14]]*15
    with pytest.raises(ValueError):
        mod.validate(rows, digest(rows))
    assert mod.validate(rows, digest(rows), unit='runner')['totals'] == [210]
    rows = [[169, 5., 169]]*15
    with pytest.raises(ValueError):
        mod.validate(rows, digest(rows), unit='runner')
    with pytest.raises(ValueError):
        mod.validate(rows, digest(rows), unit='auto')
