from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mobile_official_clock import compare_seconds, differences


def synthetic():
    distances = [0, 150, 350, 550, 750, 950]
    parts = [dict(start_m=a, end_m=b, seconds=12 if a else 11)
             for a, b in zip(distances, distances[1:])]
    cols = ('600m', '400m', '200m', 'Fnsh')
    return dict(time=59, distance=950, split=dict.fromkeys(cols, 12), kmh=dict.fromkeys(cols, 60)), parts


def test_residual_is_not_measured():
    row, parts = synthetic()
    assert compare_seconds(row, parts, 59) == {
        'finish': [0], 'cells': [0]*4, 'measured_first': [], 'residual': [0]}
    row['time'] = 58.5
    r = compare_seconds(row, parts, 59)
    assert r['finish'] == r['residual'] == [-.5] and r['cells'] == [0]*4


def test_missing_or_incoherent_speed_eliminates_residual():
    row, parts = synthetic()
    row['kmh']['600m'] = 75
    r = compare_seconds(row, parts, 59)
    assert 'residual' not in r and len(r['cells']) == 3


def test_gapped_or_other_distance_does_not_compare():
    row, parts = synthetic()
    with pytest.raises(ValueError):
        compare_seconds(row, parts[:-1], 59)
    with pytest.raises(ValueError):
        compare_seconds(row, parts[:1]+parts[2:], 59)
    with pytest.raises(ValueError):
        compare_seconds(row, parts, float('inf'))


def test_signed_magnitude_tolerance():
    out = differences([-.02, .5, 1., 0., -.21])
    assert out == dict(n=5, median_absolute=.21, mean_absolute=.346, max_absolute=1.,
                       lower=2, higher=2, within_002=2, within_050=4)
