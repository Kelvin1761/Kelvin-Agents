import csv
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_job as job
import colab_queue as queue

NOW = datetime(2026, 12, 22, 10, tzinfo=ZoneInfo('Asia/Hong_Kong'))
START = '2026-12-22T12:00:00+08:00'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def data(tmp_path, monkeypatch):
    script = tmp_path / 'cloud.py'
    script.write_text('print(1)\n')
    training = []
    for i in range(3):
        p = tmp_path / f'features_{i}.csv'
        p.write_text('date,pos\n2024-01-01,1\n')
        training.append(p)
    current = tmp_path / 'prerace.csv'
    current.write_text('date,n,race,x_l1_pos,x_l1_odds\n2026-12-22,1,1,2,3\n')
    frozen = {'cloud_sha256': digest(script), 'training_sha256': {p.name: digest(p) for p in training},
              'input_columns': ['date', 'n', 'race', 'x_l1_pos', 'x_l1_odds']}
    resource = tmp_path / 'frozen.json'
    resource.write_text(json.dumps(frozen))
    monkeypatch.setattr(job, 'TABICL_RESOURCE', resource)
    monkeypatch.setattr(job, 'TABICL_RESOURCE_SHA256', digest(resource))
    return script, training, current


def validate(data, start=START, clock=lambda: NOW):
    script, training, current = data
    return job.validate_tabicl(script, [*training, current], start, clock=clock)


def args(data):
    script, training, current = data
    return {'script': str(script), 'input': [str(p) for p in [*training, current]],
            'job_category': job.TABICL_CATEGORY, 'first_race_start': START}


def test_valid_queue_and_staged_upload_validation(data, tmp_path):
    q = queue.Queue(tmp_path / 'queue', clock=lambda: NOW)
    ident = q.add(args(data), 'test', 0, 1, 1)
    item = q.items('pending')[0][1]
    assert item['id'] == ident
    options = SimpleNamespace(**{**item['args'], 'dry_run': True, 'output': [], 'clock': lambda: NOW,
                                 'expected_hashes': item['hashes']})
    assert job.run_job(options) == 0


@pytest.mark.parametrize('extra', ['extra', 'pos', 'odds'])
def test_extra_columns_rejected(data, extra):
    data[2].write_text(f'date,n,race,x_l1_pos,x_l1_odds,{extra}\n2026-12-22,1,1,2,3,1\n')
    with pytest.raises(ValueError):
        validate(data)


@pytest.mark.parametrize('rows', [
    '2026-12-22,1,1,2,3\n2026-12-23,2,1,2,3\n',
    '2026-12-21,1,1,2,3\n',
    '2026-12-26,1,1,2,3\n',
])
def test_invalid_dates(data, rows):
    data[2].write_text('date,n,race,x_l1_pos,x_l1_odds\n' + rows)
    with pytest.raises(ValueError):
        validate(data, start=rows[:10] + 'T12:00:00+08:00')


@pytest.mark.parametrize('start,clock', [('', lambda: NOW), (START, lambda: NOW.replace(hour=12)),
                                        ('2026-12-22T12:00:00', lambda: NOW)])
def test_invalid_start(data, start, clock):
    with pytest.raises(ValueError):
        validate(data, start, clock)


def test_bad_hashes(data):
    data[1][0].write_text('changed')
    with pytest.raises(ValueError):
        validate(data)
    data[1][0].write_text('date,pos\n2024-01-01,1\n')
    data[0].write_text('changed')
    with pytest.raises(ValueError):
        validate(data)


def test_more_than_one_prerace(data, tmp_path):
    other = tmp_path / 'other' / 'prerace.csv'
    other.parent.mkdir()
    other.write_bytes(data[2].read_bytes())
    with pytest.raises(ValueError):
        job.validate_tabicl(data[0], [*data[1], data[2], other], START, clock=lambda: NOW)


def test_changed_after_enqueue_rejected_at_snapshot(data, tmp_path):
    q = queue.Queue(tmp_path / 'queue', clock=lambda: NOW)
    q.add(args(data), 'test', 0, 1, 1)
    item = q.items('pending')[0][1]
    data[2].write_text('date,n,race,x_l1_pos,x_l1_odds\n2026-12-22,2,1,2,3\n')
    options = SimpleNamespace(**{**item['args'], 'dry_run': True, 'output': [], 'clock': lambda: NOW,
                                 'expected_hashes': item['hashes']})
    assert job.run_job(options) == 2


def test_other_category_still_rejects_prerace(data, tmp_path):
    params = {**queue.DEFAULTS, 'script': str(data[0]), 'input': [str(data[2])],
              'title': 'test', 'dry_run': True}
    assert job.run_job(SimpleNamespace(**params)) == 2
    q = queue.Queue(tmp_path / 'queue', clock=lambda: NOW)
    with pytest.raises(ValueError):
        q.add({'script': str(data[0]), 'input': [str(data[2])]}, 'test', 0, 1, 1)
