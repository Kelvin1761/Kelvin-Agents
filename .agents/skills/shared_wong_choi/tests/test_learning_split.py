import builtins
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_split as split
from au_eval import date_partitions


def test_freeze_write_once_and_tampering(tmp_path):
    result = split.freeze_split(tmp_path, 'au', ['b', 'a'], 'rule', {'source': 'test'})
    assert result['keys'] == ['a', 'b']
    assert split.read_split(tmp_path, 'au') == result
    with pytest.raises(FileExistsError):
        split.freeze_split(tmp_path, 'au', ['c'], 'other', {})
    path = tmp_path / 'learning/splits/au.json'
    data = json.loads(path.read_text())
    data['keys'][0] = 'changed'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        split.read_split(tmp_path, 'au')


def test_symlink_refused(tmp_path):
    split.freeze_split(tmp_path, 'au', ['a'], 'rule', {})
    target = tmp_path / 'learning/splits/hkjc.json'
    target.symlink_to('au.json')
    with pytest.raises(OSError):
        split.read_split(tmp_path, 'hkjc')
    with pytest.raises(FileExistsError):
        split.freeze_split(tmp_path, 'hkjc', [], 'rule', {})


@pytest.mark.parametrize('count', [0, 1, 2, 7, 20, 100])
def test_au_matches_date_partitions(count):
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(count)]
    indexes, _ = date_partitions([{'date': d} for d in dates])
    dirs = [Path('/unused') / (d + '_meeting') for d in reversed(dates)]
    assert split.au_dev_dates(dirs + dirs) == [dates[i] for i in indexes]


def test_hkjc_boundaries_and_no_file_reads(monkeypatch):
    dirs = [Path('/unused') / (d + '_meeting') for d in
            ['2020-08-31', '2020-09-01', '2024-07-31', '2024-08-01', '2023-02-30']]
    def fail(*args, **kwargs):
        raise AssertionError('file read')
    monkeypatch.setattr(builtins, 'open', fail)
    monkeypatch.setattr(Path, 'read_bytes', fail)
    assert split.hkjc_dev_dates(dirs) == ['2020-09-01', '2024-07-31']
    assert split.au_dev_dates(dirs) == ['2020-08-31', '2020-09-01', '2024-07-31']


def test_cli_dry_run_and_freeze(tmp_path):
    corpus = tmp_path / 'corpus'
    corpus.mkdir()
    for name in ('2024-01-01_A', '2024-01-02_B'):
        (corpus / name).mkdir()
    control = tmp_path / 'control'
    cmd = [sys.executable, str(Path(split.__file__)), 'freeze', '--domain', 'au',
           '--control-root', str(control), '--corpus-root', str(corpus)]
    result = subprocess.run(cmd + ['--dry-run'], check=True, capture_output=True, text=True)
    assert '1 dev dates' in result.stdout
    assert not control.exists()
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    assert split.read_split(control, 'au')['keys'] == ['2024-01-01']
