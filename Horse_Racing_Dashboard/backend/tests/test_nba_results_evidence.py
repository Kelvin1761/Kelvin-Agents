import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import settlement_exporter as exporter
from nba_results_brief import results_brief_by_sha, write_results_brief
from nba_daily_auto import nba_market_ledger as ledger


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def test_versions_and_lookup(tmp_path):
    path = tmp_path / 'Results_Brief_2026-12-01.json'
    old = b'{"legacy":true}'
    path.write_bytes(old)
    write_results_brief(path, {'new': True})
    new = path.read_bytes()
    versions = tmp_path / '_results_brief_versions'
    assert (versions / (sha(old) + '.json')).read_bytes() == old
    assert (versions / (sha(new) + '.json')).read_bytes() == new
    assert results_brief_by_sha(tmp_path, sha(old)).read_bytes() == old
    assert results_brief_by_sha(tmp_path, sha(new)) == path
    write_results_brief(path, {'new': True})
    assert len(list(versions.glob('*.json'))) == 2
    assert results_brief_by_sha(tmp_path, '../bad') is None


def test_proposal_uses_ledger_sha_and_reports_missing(tmp_path, monkeypatch):
    day = '2026-12-02'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    path = folder / 'Results_Brief_2026-12-01.json'
    def brief(points):
        return {'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'NYK'},
                           'status': 'Final', 'players': [{'name': 'A Player', 'minutes': 30, 'pts': points}]}]}
    write_results_brief(path, brief(25))
    old_sha = sha(path.read_bytes())
    write_results_brief(path, brief(5))
    root = tmp_path / 'ledger-root'
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(root))
    ledger.append_rows(root, day, [{'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'player': 'A Player',
                                    'market': 'pts', 'line': 20, 'side': 'over', 'results_sha256': old_sha}])
    monkeypatch.setattr(exporter, 'export_nba_snapshot', lambda *args, **kwargs: {'recommendations': [{
        'id': 'one', 'event_name': 'BOS @ NYK', 'bet_type': 'single',
        'settlement_contract': {'player': 'A Player', 'stat': 'PTS', 'line': 20}}]})
    proposal = exporter.export_nba_settlements(folder)
    assert proposal['settlements'][0]['status'] == 'won'
    assert old_sha in proposal['settlements'][0]['source_ref']
    assert ledger.missing_results_evidence(folder, day, root=root) == []
    (folder / '_results_brief_versions' / (old_sha + '.json')).unlink()
    proposal = exporter.export_nba_settlements(folder)
    assert not proposal['settlements']
    assert any('evidence_missing' in warning for warning in proposal['warnings'])
    assert ledger.missing_results_evidence(folder, day, root=root) == [f'nba_results_evidence_missing:{old_sha}']


def test_combo_reads_each_leg_version(tmp_path, monkeypatch):
    day = '2026-12-02'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    path = folder / 'Results_Brief_2026-12-01.json'
    def brief(a, b):
        return {'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'NYK'}, 'status': 'Final',
                           'players': [{'name': 'A', 'minutes': 30, 'pts': a},
                                       {'name': 'B', 'minutes': 30, 'pts': b}]}]}
    write_results_brief(path, brief(25, 5))
    first = sha(path.read_bytes())
    write_results_brief(path, brief(5, 25))
    second = sha(path.read_bytes())
    root = tmp_path / 'ledger-root'
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(root))
    ledger.append_rows(root, day, [{'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'player': name,
                                   'market': 'pts', 'line': 20, 'side': 'over', 'results_sha256': digest}
                                  for name, digest in [('A', first), ('B', second)]])
    monkeypatch.setattr(exporter, 'export_nba_snapshot', lambda *args, **kwargs: {'recommendations': [{
        'id': 'combo', 'event_name': 'BOS @ NYK', 'bet_type': 'combo',
        'legs': [{'player': n, 'stat': 'PTS', 'line': 20} for n in ('A', 'B')]}]})
    result = exporter.export_nba_settlements(folder)
    assert result['settlements'][0]['status'] == 'won'
    assert [leg['status'] for leg in result['settlements'][0]['legs']] == ['won', 'won']


def test_old_archive_failure_preserves_exact_bytes_and_retries(tmp_path, monkeypatch):
    import pytest
    import nba_results_brief as helper
    path = tmp_path / 'Results_Brief_2026-12-01.json'
    old = b'{ "old": true }\r\n'
    path.write_bytes(old)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise PermissionError('archive denied')
        patch.setattr(helper, '_archive', fail)
        with pytest.raises(RuntimeError, match='previous.*archive|archive.*previous'):
            write_results_brief(path, {'new': True})
    assert path.read_bytes() == old
    write_results_brief(path, {'new': True})
    assert json.loads(path.read_bytes()) == {'new': True}
    assert results_brief_by_sha(tmp_path, sha(old)).read_bytes() == old


def test_only_new_archive_fails_after_previous_version_is_saved(tmp_path, monkeypatch):
    import pytest
    import nba_results_brief as helper
    path = tmp_path / 'Results_Brief_2026-12-02.json'
    old = b'{ "legacy": true }'
    path.write_bytes(old)
    archive = helper._archive
    def archive_old_only(folder, raw):
        if raw != old:
            raise PermissionError('new version denied')
        archive(folder, raw)
    monkeypatch.setattr(helper, '_archive', archive_old_only)
    with pytest.warns(RuntimeWarning, match='archive failed'):
        write_results_brief(path, {'new': True})
    assert json.loads(path.read_bytes()) == {'new': True}
    assert results_brief_by_sha(tmp_path, sha(old)).read_bytes() == old


def test_unarchived_history_and_atomic_read(tmp_path, monkeypatch):
    import nba_results_brief as helper
    day = '2026-12-02'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    path = folder / 'Results_Brief_2026-12-01.json'
    def raw(points):
        return json.dumps({'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'NYK'},
            'status': 'Final', 'players': [{'name': 'A', 'minutes': 30, 'pts': points}]}]}).encode()
    path.write_bytes(raw(25))
    old = sha(raw(5))
    root = tmp_path / 'ledger'
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(root))
    monkeypatch.setattr(exporter, 'export_nba_snapshot', lambda *a, **k: {'recommendations': [
        {'id': 'one', 'event_name': 'BOS @ NYK', 'bet_type': 'single',
         'settlement_contract': {'player': 'A', 'stat': 'PTS', 'line': 20}}]})
    marker = helper.partial_index_marker(path)
    marker.touch()
    with monkeypatch.context() as patch:
        original = Path.read_bytes
        def guarded(file):
            assert file != path, 'marked primary must not be read'
            return original(file)
        patch.setattr(Path, 'read_bytes', guarded)
        blocked = exporter.export_nba_settlements(folder)
    assert not blocked['settlements'] and 'nba_results_index_partial' in blocked['warnings']
    path.rename(folder / 'Results_Brief_2026-11-30.json')
    blocked = exporter.export_nba_settlements(folder)
    assert not blocked['settlements'] and 'nba_results_index_partial' in blocked['warnings']
    (folder / 'Results_Brief_2026-11-30.json').rename(path)
    marker.unlink()
    baseline = exporter.export_nba_settlements(folder)
    ledger.append_rows(root, day, [{'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'player': 'A',
        'market': 'pts', 'line': 20, 'side': 'over', 'results_sha256': old, 'settled_at': '2026-12-02T00:00:00Z'}])
    result = exporter.export_nba_settlements(folder)
    assert len(result['settlements']) == len(baseline['settlements']) == 1
    marked = result['settlements'][0].copy()
    assert marked.pop('evidence_unverified') is True
    marked.pop('settled_at'); baseline['settlements'][0].pop('settled_at')
    assert marked == baseline['settlements'][0]
    path.write_bytes(raw(5))
    original = helper.Path.read_bytes
    reads = []
    def overwrite_after_read(p):
        data = original(p)
        if p == path:
            reads.append(p)
            if len(reads) == 2:
                path.write_bytes(raw(25))
        return data
    monkeypatch.setattr(helper.Path, 'read_bytes', overwrite_after_read)
    result = exporter.export_nba_settlements(folder)
    assert len(reads) >= 2
    assert result['settlements'][0]['status'] == 'lost'
    assert 'evidence_unverified' not in result['settlements'][0]


def test_boundary_archive_failure_and_missing_partial_current(tmp_path, monkeypatch):
    import pytest
    import nba_results_brief as helper
    day = '2026-12-17'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    path = folder / 'Results_Brief_2026-12-17.json'
    def brief(points):
        return {'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'NYK'}, 'status': 'Final',
                           'players': [{'name': 'A', 'minutes': 30, 'pts': points}]}]}
    def fail(*args):
        raise PermissionError('archive denied')
    monkeypatch.setattr(helper, '_archive', fail)
    with pytest.warns(RuntimeWarning):
        write_results_brief(path, brief(5))
    digest = sha(path.read_bytes())
    root = tmp_path / 'ledger'
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(root))
    ledger.append_rows(root, day, [{'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'player': 'A',
        'market': 'pts', 'line': 20, 'side': 'over', 'results_sha256': digest,
        'settled_at': '2026-12-16T13:00:00Z'}])  # midnight Sydney
    monkeypatch.setattr(exporter, 'export_nba_snapshot', lambda *a, **k: {'recommendations': [
        {'id': 'one', 'event_name': 'BOS @ NYK', 'bet_type': 'single',
         'settlement_contract': {'player': 'A', 'stat': 'PTS', 'line': 20}}]})
    with pytest.raises(RuntimeError, match='previous'):
        write_results_brief(path, brief(25))
    assert sha(path.read_bytes()) == digest
    # Simulate pre-existing historical damage, before overwrites were guarded.
    path.write_text(json.dumps(brief(25)))
    result = exporter.export_nba_settlements(folder)
    assert not result['settlements'] and any('evidence_missing' in w for w in result['warnings'])
    versions = folder / '_results_brief_versions'
    versions.mkdir()
    (versions / (digest + '.json')).write_bytes(json.dumps(brief(5), ensure_ascii=False, indent=2).encode())
    for current in (None, {'index_partial': True}):
        if current is None:
            path.unlink()
        else:
            path.write_text(json.dumps(current))
        result = exporter.export_nba_settlements(folder)
        assert result['settlements'][0]['status'] == 'lost'

    original = Path.read_bytes
    def denied(p):
        if p.name == digest + '.json':
            raise PermissionError('denied')
        return original(p)
    monkeypatch.setattr(Path, 'read_bytes', denied)
    result = exporter.export_nba_settlements(folder)
    assert not result['settlements'] and any('evidence_missing' in w for w in result['warnings'])


def test_unreadable_evidence_is_warning_not_crash(tmp_path, monkeypatch):
    day = '2026-12-02'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    root = tmp_path / 'ledger-root'
    ledger.append_rows(root, day, [{'row_type': 'settlement', 'game_tag': 'BOS_NYK', 'player': 'A Player',
                                    'market': 'pts', 'line': 20, 'side': 'over', 'results_sha256': 'ab' * 32}])
    import nba_results_brief
    def denied(*args, **kwargs):
        raise PermissionError('denied')
    monkeypatch.setattr(nba_results_brief, 'results_brief_by_sha', denied)
    assert ledger.missing_results_evidence(folder, day, root=root) == [
        f"nba_results_evidence_unreadable:{'ab' * 32}:PermissionError"]
