import json
from pathlib import Path

import pandas as pd
import pytest

import build_dataset as b
import train_gbm as t


def test_au_partition_whole_dates_and_inventory(tmp_path):
    days = [f'2026-01-{i:02}' for i in range(1, 21)]
    dirs = []
    for i, day in enumerate(days):
        p = tmp_path / f'{day}_track'
        p.mkdir()
        (p / 'Race_1_Logic.json').touch()
        dirs.append(p)
    dev, end = b.au_split(dirs)
    assert end == '2026-01-17'
    assert {x['date'] for x in dev} == set(days[:17])


def test_hkjc_filter_and_complete_race(tmp_path):
    def race(day):
        return {'arm': 'x', 'date': day, 'meeting': day, 'race': 1, 'field': 4,
                'horses': [{'n': i, 'pos': i, 'raw': 60, 'f': {'form': i}, 'm': {}} for i in range(1, 5)]}
    p = tmp_path / 'replay.jsonl'
    p.write_text('\n'.join(json.dumps(race(d)) for d in ['2020-08-31', '2020-09-01', '2024-07-31', '2024-09-01']))
    rows, end = b.hkjc_rows(p)
    assert {x['date'] for x in rows} == {'2020-09-01', '2024-07-31'}
    assert end == '2024-07-31'


def test_output_and_training_reject_post_boundary(tmp_path):
    rows = [{'race_key': f'R{day}', 'date': day, 'horse_number': i,
             'finish_pos': i, 'sp': None, 'engine_score': 60, 'leaf__f': i}
            for day in ['2020-09-01', '2021-09-01'] for i in range(1, 5)]
    path = b.write_dataset(rows, '2024-07-31', tmp_path / 'data.parquet', 'hkjc')
    data, features = t.prepare(t.read_input(path))
    assert features == ['leaf__f']
    assert len(list(t.folds(data))) == 1
    rows[0]['date'] = '2024-09-01'
    with pytest.raises(AssertionError):
        b.write_dataset(rows, '2024-07-31', tmp_path / 'bad.parquet', 'hkjc')
    data.loc[0, 'date'] = pd.Timestamp('2024-09-01')
    with pytest.raises(ValueError):
        t.prepare(data)
