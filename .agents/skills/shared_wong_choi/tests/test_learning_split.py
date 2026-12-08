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


def test_sports_ids_boundaries_and_stability(tmp_path):
    leg = {'player': 'A', 'market': 'pts', 'ou_line': 21.5, 'side': 'over'}
    base = {'day': '2026-11-30', 'game_tag': 'X_Y', 'state': 'won', 'legs': [leg]}
    nba = [base, {**base, 'id': 'fixed', 'state': 'lost'},
           {**base, 'state': 'void'}, {**base, 'state': 'pending'},
           {**base, 'day': '2026-12-01'}, {**base, 'day': 'invalid'}]
    keys = split.nba_dev_ids(nba)
    assert keys == ['2026-11-30|X_Y|A|pts|21.5|over', 'fixed']
    assert split._keys_hash(keys) == split._keys_hash(split.nba_dev_ids(list(reversed(nba))))
    rows = [{'id': i, 'match_date': day, 'result_status': status} for i, day, status in [
        (1, '2026-11-30', 'WON'), (2, '2026-11-30', 'LOST'),
        (3, '2026-11-30', 'VOID'), (4, '2026-11-30', 'PENDING'),
        (5, '2026-12-01', 'WON')]]
    assert split.tennis_dev_ids(rows) == ['1', '2']
    assert split._keys_hash(split.tennis_dev_ids(rows)) == split._keys_hash(split.tennis_dev_ids(rows[::-1]))


def test_tennis_sql_readonly_and_cli_dry_run(tmp_path, monkeypatch, capsys):
    import sqlite3
    db = tmp_path / 'tennis.db'
    with sqlite3.connect(db) as conn:
        conn.executescript('CREATE TABLE featured_picks (id INTEGER, prop_id INTEGER, match_date TEXT);'
                           'CREATE TABLE prop_tracker (id INTEGER, result_status TEXT);'
                           "INSERT INTO featured_picks VALUES (1, 11, '2026-11-30'), (2, 12, '2026-12-01');"
                           "INSERT INTO prop_tracker VALUES (11, 'WON'), (12, 'WON');")
    monkeypatch.setattr(split, '_tennis_db', lambda: db)
    control = tmp_path / 'control'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'tennis',
                                     '--control-root', str(control), '--dry-run'])
    assert split.main() == 0
    assert '1 dev ids' in capsys.readouterr().out
    assert not control.exists()
    monkeypatch.setattr(split, '_tennis_db', lambda: tmp_path / 'missing.db')
    assert split.main() == 1
    assert 'power_profile_missing' in capsys.readouterr().err
    assert not control.exists()


def test_nba_cli_empty_and_dry_run(tmp_path, monkeypatch, capsys):
    control = tmp_path / 'control'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'nba',
                                     '--control-root', str(control), '--dry-run'])
    monkeypatch.setattr(split, '_nba_records', lambda: [{'id': 'x', 'day': '2026-11-30', 'state': 'won'}])
    assert split.main() == 0
    assert '1 dev ids' in capsys.readouterr().out
    assert not control.exists()
    monkeypatch.setattr(split, '_nba_records', lambda: [])
    assert split.main() == 1
    assert 'power_profile_missing' in capsys.readouterr().err
    assert not control.exists()


def test_sports_freeze_manifest_and_missing_never_write(tmp_path, monkeypatch):
    row = {'id': 'nba:2026-11-30:X:featured', 'day': '2026-11-30', 'state': 'won'}
    monkeypatch.setattr(split, '_nba_records', lambda: [row])
    control = tmp_path / 'control'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'nba',
                                     '--control-root', str(control)])
    assert split.main() == 0
    manifest = split.read_split(control, 'nba')
    assert manifest['keys'] == [row['id']]
    assert manifest['keys_sha256'] == split._keys_hash(split.nba_dev_ids([row]))
    other = tmp_path / 'empty'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'nba',
                                     '--control-root', str(other)])
    monkeypatch.setattr(split, '_nba_records', lambda: [])
    assert split.main() == 1
    assert not other.exists()
