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

NOW = datetime(2026, 12, 23, 9, tzinfo=ZoneInfo('Asia/Hong_Kong'))
START = '2026-12-23T18:40:00+08:00'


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
    import importlib.util
    testfile = Path(__file__).resolve().parents[2] / 'skills/hkjc_racing/hkjc_daily_auto/tests/test_tabicl_paper.py'
    spec = importlib.util.spec_from_file_location('paper_fixtures', testfile)
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    paper = fixtures.paper
    meeting, _, _ = fixtures.meeting_fixture(tmp_path)
    monkeypatch.setattr(job.wongchoi_paths, 'HK_RACING', tmp_path)
    frozen = json.loads(paper.FROZEN.read_text())
    frozen['cloud_sha256'] = digest(script)
    frozen['training_sha256'] = {p.name: digest(p) for p in training}
    resource = tmp_path / 'frozen.json'
    resource.write_text(json.dumps(frozen))
    monkeypatch.setattr(paper, 'FROZEN', resource)
    monkeypatch.setattr(job, 'TABICL_RESOURCE', resource)
    monkeypatch.setattr(job, 'TABICL_RESOURCE_SHA256', digest(resource))
    out = tmp_path / 'prepared'
    paper.prepare(meeting, out)
    current = out / 'prerace.csv'
    return script, training, current



def validate(data, start=START, clock=lambda: NOW):
    script, training, current = data
    return job.validate_tabicl(script, [*training, current], start, manifest_path=current.parent / 'manifest.json', clock=clock)


def args(data):
    script, training, current = data
    return {'script': str(script), 'input': [str(p) for p in [*training, current]],
            'job_category': job.TABICL_CATEGORY, 'first_race_start': START,
            'prepare_manifest': str(current.parent / 'manifest.json')}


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


@pytest.mark.parametrize('start,clock', [('', lambda: NOW), (START, lambda: NOW.replace(hour=19)),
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


def test_manifest_required_and_tampering_rejected(data, tmp_path):
    with pytest.raises(ValueError, match='manifest required'):
        job.validate_tabicl(data[0], [*data[1], data[2]], START, clock=lambda: NOW)
    manifest_path = data[2].parent / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    with pytest.raises(ValueError, match='first race'):
        validate(data, '2026-12-23T19:10:00+08:00')
    manifest['races']['1']['start_utc'] = '2026-12-23T11:10:00+00:00'
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='manifest'):
        validate(data)


def test_tampered_csv_even_with_updated_manifest_rejected(data):
    current = data[2]
    text = current.read_text().replace(',5.0,', ',999.0,', 1)
    assert text != current.read_text()
    current.write_text(text)
    manifest_path = current.parent / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['prerace_sha256'] = digest(current)
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='manifest'):
        validate(data)


def test_untrusted_meeting_root_rejected(data, monkeypatch, tmp_path):
    monkeypatch.setattr(job.wongchoi_paths, 'HK_RACING', tmp_path / 'trusted')
    with pytest.raises(ValueError, match='trusted HKJC'):
        validate(data)


@pytest.mark.parametrize('missing', ['manifest', 'cache'])
def test_missing_validation_source_fails_one_job_and_continues(data, tmp_path, monkeypatch, missing):
    q = queue.Queue(tmp_path / 'queue', clock=lambda: NOW)
    q.add(args(data), 'broken', 1, 1, 1, ident='broken')
    script = tmp_path / 'other.py'
    script.write_text('print(1)')
    q.add({'script': str(script)}, 'other', 0, 1, 1, ident='other')
    target = data[2].parent / 'manifest.json' if missing == 'manifest' else tmp_path / '2026-12-23_HappyValley/.hkjc_cache/profile_cache.json'
    target.unlink()
    monkeypatch.setattr(queue, 'process_start', lambda pid: 'test')
    monkeypatch.setattr(q, 'usage', lambda: {'balance': 100, 'active': 0})
    monkeypatch.setattr(q, 'verify', lambda *a, **kw: 'stopped')
    q.job_runner = lambda options: 0
    assert q.run_once() == 1
    assert [item['id'] for _, item in q.items('failed')] == ['broken']
    assert [item['id'] for _, item in q.items('done')] == ['other']


def test_full_f2_training_uses_prerace_validation(data, monkeypatch):
    script, training, current = data
    columns = [*queue.HKJC_VIEW_COLUMNS, *queue.HKJC_CLEAN_COLUMNS]
    for path in training:
        path.write_text(','.join(columns) + '\n' + ','.join('2024-01-01' if c == 'date' else '1' for c in columns) + '\n')
    resource = job.TABICL_RESOURCE
    frozen = json.loads(resource.read_text())
    frozen['training_sha256'] = {p.name: digest(p) for p in training}
    resource.write_text(json.dumps(frozen))
    monkeypatch.setattr(job, 'TABICL_RESOURCE_SHA256', digest(resource))
    import hkjc_tabicl_paper as paper
    meeting = json.loads((current.parent / 'manifest.json').read_text())['meeting']
    new_dir = current.parent.parent / 'prepared_updated'
    paper.prepare(Path(meeting), new_dir)
    queue.validate_job(args((script, training, new_dir / 'prerace.csv')), 'prerace', 0, 1, 1, clock=lambda: NOW)
