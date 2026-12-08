import builtins
from datetime import date, datetime, timedelta, timezone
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
    with pytest.raises(OSError):
        split.freeze_split(tmp_path, 'hkjc', [], 'rule', {})


@pytest.mark.parametrize('count', [0, 1, 2, 7, 20, 100])
def test_au_matches_date_partitions(count):
    dates = [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(count)]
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
    assert split.au_dev_dates(dirs) == []


def test_cli_dry_run_and_freeze(tmp_path):
    source = tmp_path / 'source'
    split.freeze_split(source, 'au', ['2024-01-01'], 'official', {})
    control = tmp_path / 'control'
    cmd = [sys.executable, str(Path(split.__file__)), 'freeze', '--domain', 'au',
           '--control-root', str(control), '--source-control-root', str(source)]
    result = subprocess.run(cmd + ['--dry-run'], check=True, capture_output=True, text=True)
    assert '1 dev dates' in result.stdout
    assert not control.exists()
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    assert split.read_split(control, 'au')['keys'] == ['2024-01-01']


def test_sports_ids_boundaries_and_stability(tmp_path):
    leg = {'player': 'A', 'market': 'pts', 'ou_line': 21.5, 'side': 'over'}
    base = {'day': '2026-11-30', 'game_tag': 'X_Y', 'state': 'won', 'settled_at': '2026-12-01T00:00:00Z', 'legs': [leg]}
    nba = [base, {**base, 'id': 'fixed', 'state': 'lost'},
           {**base, 'state': 'void'}, {**base, 'state': 'pending'},
           {**base, 'day': '2026-12-01'}, {**base, 'day': 'invalid'}]
    keys = split.nba_dev_ids(nba, datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert keys == ['2026-11-30|X_Y|A|pts|21.5|over', 'fixed']
    assert split._keys_hash(keys) == split._keys_hash(split.nba_dev_ids(list(reversed(nba)), datetime(2026, 12, 2, tzinfo=timezone.utc)))
    rows = [{'id': i, 'match_date': day, 'result_status': status, 'settled_at': '2026-12-01T00:00:00Z'} for i, day, status in [
        (1, '2026-11-30', 'WON'), (2, '2026-11-30', 'LOST'),
        (3, '2026-11-30', 'VOID'), (4, '2026-11-30', 'PENDING'),
        (5, '2026-12-01', 'WON')]]
    assert split.tennis_dev_ids(rows, datetime(2026, 12, 2, tzinfo=timezone.utc)) == ['1', '2']
    assert split._keys_hash(split.tennis_dev_ids(rows, datetime(2026, 12, 2, tzinfo=timezone.utc))) == split._keys_hash(split.tennis_dev_ids(rows[::-1], datetime(2026, 12, 2, tzinfo=timezone.utc)))


def test_tennis_sql_readonly_and_cli_dry_run(tmp_path, monkeypatch, capsys):
    import sqlite3
    db = tmp_path / 'tennis.db'
    with sqlite3.connect(db) as conn:
        conn.executescript('CREATE TABLE featured_picks (id INTEGER, prop_id INTEGER, match_date TEXT);'
                           'CREATE TABLE prop_tracker (id INTEGER, result_status TEXT, settled_at TEXT);'
                           "INSERT INTO featured_picks VALUES (1, 11, '2026-11-30'), (2, 12, '2026-12-01');"
                           "INSERT INTO prop_tracker VALUES (11, 'WON', '2026-11-30T00:00:00Z'), (12, 'WON', '2026-12-01T00:00:00Z');")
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
    monkeypatch.setattr(split, '_nba_records', lambda cutoff=None: [{'id': 'x', 'day': '2026-11-30', 'state': 'won', 'settled_at': '2026-11-30T00:00:00Z'}])
    assert split.main() == 0
    assert '1 dev ids' in capsys.readouterr().out
    assert not control.exists()
    monkeypatch.setattr(split, '_nba_records', lambda cutoff=None: [])
    assert split.main() == 1
    assert 'power_profile_missing' in capsys.readouterr().err
    assert not control.exists()


def test_sports_freeze_manifest_and_missing_never_write(tmp_path, monkeypatch):
    row = {'id': 'nba:2026-11-30:X:featured', 'day': '2026-11-30', 'state': 'won', 'settled_at': '2026-11-30T00:00:00Z'}
    monkeypatch.setattr(split, '_nba_records', lambda cutoff=None: [row])
    control = tmp_path / 'control'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'nba',
                                     '--control-root', str(control), '--cutoff-utc', '2026-12-02T00:00:00Z'])
    assert split.main() == 0
    manifest = split.read_split(control, 'nba')
    assert manifest['keys'] == [row['id']]
    assert manifest['keys_sha256'] == split._keys_hash(split.nba_dev_ids([row], datetime(2026, 12, 2, tzinfo=timezone.utc)))
    other = tmp_path / 'empty'
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'nba',
                                     '--control-root', str(other), '--cutoff-utc', '2026-12-02T00:00:00Z'])
    monkeypatch.setattr(split, '_nba_records', lambda cutoff=None: [])
    assert split.main() == 1
    assert not other.exists()


def test_settlement_cutoff_is_strict():
    cutoff = datetime(2026, 12, 2, tzinfo=timezone.utc)
    nba = {'id': 'x', 'day': '2026-11-30', 'state': 'won'}
    tennis = {'id': 1, 'match_date': '2026-11-30', 'result_status': 'WON'}
    for time in (None, '2026-12-03T00:00:00Z', '2026-12-01T00:00:00'):
        assert split.nba_dev_ids([{**nba, 'settled_at': time}], cutoff) == []
        assert split.tennis_dev_ids([{**tennis, 'settled_at': time}], cutoff) == []
    assert split.nba_dev_ids([{**nba, 'settled_at': '2026-12-01T23:59:59Z'}], cutoff) == ['x']
    assert split.tennis_dev_ids([{**tennis, 'settled_at': '2026-12-01T23:59:59Z'}], cutoff) == ['1']


def test_ancestor_symlink_rejected(tmp_path):
    real = tmp_path / 'real'
    real.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(OSError):
        split.freeze_split(link, 'au', ['a'], 'rule', {})


def test_manifest_resealed_content_still_rejected(tmp_path):
    split.freeze_split(tmp_path, 'au', ['a'], 'rule', {})
    path = tmp_path / 'learning/splits/au.json'
    doc = json.loads(path.read_text())
    doc['rule'] = 'changed'
    doc['manifest_sha256'] = split._manifest_hash(doc)
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        split.read_split(tmp_path, 'au')


def test_au_population_includes_archive(tmp_path):
    for name in ('2026-08-05_A', 'Archive/2026-08-06_B'):
        (tmp_path / name).mkdir(parents=True)
    meetings = split.corpus_paths.meeting_dirs(tmp_path)
    assert split.au_dev_dates(meetings) == ['2026-08-05']


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba', 'tennis'])
def test_export_dev_filters_seals_and_is_write_once(tmp_path, domain):
    rows = [{'date': '2024-07-31', 'id': 1}, {'date': '2024-08-01', 'id': 2}]
    if domain == 'au':
        rows = [dict(r, meeting=r['date'] + '_Test') for r in rows]
    if domain == 'nba':
        rows = [dict(r, day=r['date'], state='won', settled_at='2024-08-02T00:00:00Z') for r in rows]
    elif domain == 'tennis':
        rows = [dict(r, match_date=r['date'], result_status='WON', settled_at='2024-08-02T00:00:00Z') for r in rows]
    keys = ['2024-07-31'] if domain in ('au', 'hkjc') else ['1']
    split.freeze_split(tmp_path, domain, keys, 'test', {})
    raw = (json.dumps({'races': rows}) if domain == 'au' else ''.join(json.dumps(r) + '\n' for r in rows)).encode()
    digest = split.export_dev(tmp_path, domain, raw)
    path = tmp_path / 'learning' / 'splits' / (domain + '.dev.json')
    import hashlib
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert split.read_dev(tmp_path, domain) == rows[:1]
    with pytest.raises(FileExistsError):
        split.export_dev(tmp_path, domain, raw)
    path.write_text('[]')
    with pytest.raises(ValueError, match='seal mismatch'):
        split.read_dev(tmp_path, domain)


def test_dev_symlink_rejected(tmp_path):
    split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    path = tmp_path / 'learning/splits/au.dev.json'
    path.symlink_to('au.json')
    with pytest.raises(OSError):
        split.read_dev(tmp_path, 'au')
    with pytest.raises(ValueError, match='empty dev'):
        split.export_dev(tmp_path, 'au', b'{"races": []}')


@pytest.mark.parametrize('meeting', ['2024-08-01_Test', '../2024-07-31_Test', '2024-07-31_../x', '2024-07-31_..', '2024-07-31_\\escape'])
def test_au_export_rejects_mismatched_or_unsafe_meeting(tmp_path, meeting):
    split.freeze_split(tmp_path, 'au', ['2024-07-31'], 'test', {})
    raw = json.dumps({'races': [{'date': '2024-07-31', 'meeting': meeting}]}).encode()
    with pytest.raises(ValueError, match='empty dev'):
        split.export_dev(tmp_path, 'au', raw)
    assert not (tmp_path / 'learning/splits/au.dev.json').exists()


def test_previously_sealed_empty_dev_rejected(tmp_path):
    import hashlib
    split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    path = tmp_path / 'learning/splits/au.dev.json'
    path.write_bytes(b'[]')
    path.with_suffix('.sha256').write_text(hashlib.sha256(b'[]').hexdigest())
    with pytest.raises(ValueError, match='invalid dev corpus'):
        split.read_dev(tmp_path, 'au')


@pytest.mark.parametrize('operation', ['freeze', 'read', 'optional', 'export', 'dev'])
def test_parent_traversal_rejected_before_access(tmp_path, operation):
    real = tmp_path / 'real'
    real.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    unsafe = link / '..' / 'elsewhere'
    with pytest.raises(OSError, match='traversal'):
        if operation == 'freeze':
            split.freeze_split(unsafe, 'au', ['2024-01-01'], 'test', {})
        elif operation == 'read':
            split.read_split(unsafe, 'au')
        elif operation == 'optional':
            split.optional_split(unsafe, 'au')
        elif operation == 'export':
            split.export_dev(unsafe, 'au', b'{}')
        else:
            split.read_dev(unsafe, 'au')
    assert not (tmp_path / 'elsewhere').exists()


def test_cutoff_inclusive_and_versioned_write_once(tmp_path):
    cutoff = datetime(2026, 12, 2, tzinfo=timezone.utc)
    rows = [{'id': 'same', 'day': '2026-11-30', 'state': 'won', 'settled_at': cutoff.isoformat()},
            {'id': 'late', 'day': '2026-11-30', 'state': 'lost', 'settled_at': '2026-12-02T00:00:01Z'}]
    ids = split.nba_dev_ids(rows, cutoff)
    assert ids == ['same'] == split.nba_dev_ids(rows[::-1], cutoff)
    first = split.freeze_split(tmp_path, 'nba', ids, 'rule', {'settlement_cutoff': cutoff.isoformat()})
    assert split.freeze_split(tmp_path, 'nba', ids, 'rule', {'settlement_cutoff': cutoff.isoformat()}) == first
    with pytest.raises(FileExistsError):
        split.freeze_split(tmp_path, 'nba', ['different'], 'rule', {})
    second = split.freeze_split(tmp_path, 'nba', ['different'], 'rule', {}, new_version=True)
    assert split.read_split(tmp_path, 'nba') == second
    assert split.read_split(tmp_path, 'nba', version=1) == first
    assert split.read_split(tmp_path, 'nba', version=2) == second


def test_contract_directory_names_only(tmp_path, monkeypatch):
    au = tmp_path / 'au'
    hk = tmp_path / 'hk'
    for root, names in ((au, ['2026-08-04_old', '2026-08-05_A', '2026-08-06_B', 'Archive/2026-08-07_C', 'Archive/2026-08-05_duplicate']),
                        (hk, ['2020-09-01_ShaTin', '2024-07-31_HappyValley',
                              '2024-09-01_ShaTin', '2021-01-01_other'])):
        for name in names:
            (root / name).mkdir(parents=True, exist_ok=True)
    (au / 'AU_Historical_Raw_Race_Results.csv').write_text('Date,Pos\n2026-08-05,1\n2026-08-06,1\n2026-08-07,1\n')
    keys, summary = split.contract_dates('au', au)
    assert keys == ['2026-08-05', '2026-08-06']
    assert summary['date_count'] == 3 and len(summary['source_function_sha256']) == 64
    assert summary['clean_from'] == '2026-08-05'



def test_au_catalog_names_and_exclusions_without_artifact_reads(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(split.__file__).resolve().parents[1]))
    from shared_wong_choi import corpus_catalog
    root = tmp_path / 'AU_Racing'
    root.mkdir()
    (root / '2026-08-05_keep').mkdir()
    (root / '2026-08-06_excluded').mkdir()
    (root / 'AU_Historical_Raw_Race_Results.csv').write_text('Date,Pos\n2026-08-05,1\n2026-08-06,1\n2026-08-07,1\n')
    warm = tmp_path / 'warm'
    warm.mkdir()
    records = [(tmp_path / 'record', {'domain': 'au', 'artifact_class': 'settled-meeting',
        'source': str(root / '2026-08-07_archived'), 'destination': str(warm),
        'source_digest': {'sha256': 'x'}, 'destination_digest': {'sha256': 'x'}})]
    monkeypatch.setattr(corpus_catalog, '_load_records', lambda _: records)
    monkeypatch.setattr(split.corpus_paths, '_exclusions_for_root', lambda _: {'2026-08-06_excluded': {}})
    monkeypatch.setattr(corpus_catalog, '_verified_copy', lambda *args: pytest.fail('artifact read'))
    keys, summary = split.contract_dates('au', root)
    assert keys == ['2026-08-05']
    assert summary['date_count'] == 2


def test_hkjc_replay_date_only_excludes_holdout(tmp_path, monkeypatch):
    root = tmp_path / 'replay_all'
    for name in ('2020-08-31_old', '2020-09-01_ShaTin', '2024-07-31_HappyValley',
                 '2024-07-31_ShaTin', '2024-09-01_holdout', '2021-99-99_invalid', 'not-a-date'):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / 'secret').write_text('must not be opened')
    def fail(*args, **kwargs):
        pytest.fail('opened a file while enumerating HKJC')
    monkeypatch.setattr(builtins, 'open', fail)
    monkeypatch.setattr(Path, 'open', fail)
    monkeypatch.setattr(Path, 'read_text', fail)
    monkeypatch.setattr(Path, 'read_bytes', fail)
    keys, summary = split.contract_dates('hkjc', root, win=('2020-09-01', '2024-07-31'))
    assert keys == ['2020-09-01', '2024-07-31']
    assert set(summary) == {'split_version', 'source_root', 'date_index_sha256',
                            'source_function_sha256', 'dev_date_count'}
    assert summary['date_index_sha256'] == split._keys_hash(keys)
    assert summary['source_root'] == str(root)
    assert summary['dev_date_count'] == 2
    assert '2024-09-01' not in json.dumps([keys, summary])
    # The narrower ruler also applies independently of the fixed safety window.
    assert split.contract_dates('hkjc', root, win=('2021-01-01', '2024-07-30'))[0] == []


def test_hkjc_missing_mount_fails(monkeypatch):
    monkeypatch.setattr(split.os.path, 'ismount', lambda _: False)
    with pytest.raises(OSError, match='external volume is not mounted'):
        split.contract_dates('hkjc', split._HKJC_ROOT, win=('2020-09-01', '2024-07-31'))


def test_hkjc_missing_root_fails(tmp_path):
    with pytest.raises(OSError, match='cannot scan HKJC meeting root'):
        split.contract_dates('hkjc', tmp_path / 'missing', win=('2020-09-01', '2024-07-31'))


def test_latest_chain_fails_closed_and_proposer_uses_latest(tmp_path):
    import learning_proposer as proposer
    dates = ['2024-01-01']
    summary = {'eligible_dates': dates, 'date_index_sha256': split._keys_hash(dates)}
    split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'one', summary)
    second = split.freeze_split(tmp_path, 'au', ['2024-01-02'], 'two', {}, new_version=True)
    latest = split.optional_split(tmp_path, 'au')
    assert latest == second
    assert proposer.window_details(b'', 'au', None, split=latest)['window_end'] == '2024-01-02'
    (tmp_path / 'learning/splits/au.v2.sha256').unlink()
    assert split.read_split(tmp_path, 'au')['keys'] == ['2024-01-01']
