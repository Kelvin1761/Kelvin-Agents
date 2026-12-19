from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from leading_window import Observation, leading


def toy(code, time=59., measured=11., race=1):
    splits = ['600m', '400m', '200m', 'Fnsh']
    day = '2026-11-02'
    data = dict(date=day, distance=950, time=time,
                split=dict.fromkeys(splits, 12.), kmh=dict.fromkeys(splits, 60.))
    parts = [dict(start_m=0, end_m=150, seconds=measured)]
    parts.extend(dict(start_m=stop-200, end_m=stop, seconds=12.) for stop in [350, 550, 750, 950])
    return dict(day=day, distance=950, race=race, code=code, archive_sha='id'), data, parts


def test_lengths_and_boundaries():
    _, data, parts = toy(1)
    assert leading(data, parts, 600) == ('compared', (350, 23., 23.))
    assert leading(data, parts, 800) == ('compared', (150, 11., 11.))
    assert leading(data, parts, 1000) == ('outside', None)
    data['kmh']['400m'] = None
    assert leading(data, parts, 600) == ('missing_mobile', None)
    assert leading(data, parts, 400)[0] == 'compared'


def test_opposite_direction_and_ties_only_for_same_race():
    o = Observation()
    o.add(*toy(1))
    o.add(*toy(2, 58.9, 11.1))
    o.add(*toy(3, 59., 11.2))
    o.add(*toy(4, race=2))
    r = o.report()[600]
    assert r['pairs'] == {'opposite': 1, 'tie': 1, 'agree': 1}
    assert r['distinct_races'] == 2
    assert r['lengths'] == {350: 4}
    assert r['errors']['n'] == 4
    with pytest.raises(ValueError):
        o.add(*toy(4, race=2))


def test_bad_measurements_not_admitted():
    _, row, parts = toy(1)
    row['time'] = 36
    assert leading(row, parts, 600)[0] == "nonpositive"
    with pytest.raises(ValueError):
        leading(row, parts[:-1], 600)
    with pytest.raises(ValueError):
        leading(row, parts, 700)
