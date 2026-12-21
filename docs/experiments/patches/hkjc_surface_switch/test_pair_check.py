import json
import pytest
from pair_check import read, compare


def write(path, rows):
    path.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    return path


def row(day='2021-01-01', raw=60):
    return {'date': day, 'meeting': 'meeting', 'race': 1,
            'horses': [{'n': 1, 'pos': 1, 'raw': raw}]}


def test_coverage_and_pairing(tmp_path):
    a = read(write(tmp_path / 'a', [row()]))
    b = read(write(tmp_path / 'b', [row(raw=61)]))
    assert compare(a, b)['2020'] == {'races': 1, 'runners': 1, 'changed_races': 1, 'changed_runners': 1}
    with pytest.raises(ValueError, match='race sets'):
        compare(a, {})
    b[next(iter(b))][1]['pos'] = 2
    with pytest.raises(ValueError, match='results differ'):
        compare(a, b)


def test_reject_holdout_and_duplicate(tmp_path):
    with pytest.raises(ValueError, match='outside dev'):
        read(write(tmp_path / 'bad', [row(day='2024-08-01')]))
    with pytest.raises(ValueError, match='duplicate race'):
        read(write(tmp_path / 'duplicate', [row(), row()]))
