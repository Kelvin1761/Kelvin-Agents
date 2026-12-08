import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_split as split
import learning_registry as registry
import learning_proposer as proposer


@pytest.mark.parametrize('domain', ['nba', 'tennis'])
def test_fixed_id_must_still_be_eligible_on_export_and_read(tmp_path, domain):
    cutoff = datetime(2026, 12, 2, tzinfo=timezone.utc)
    split.freeze_split(tmp_path, domain, ['1'], 'test', {'settlement_cutoff': cutoff.isoformat()}, generated_at=cutoff)
    good = ({'id': 1, 'day': '2026-11-30', 'state': 'won'} if domain == 'nba'
            else {'id': 1, 'match_date': '2026-11-30', 'result_status': 'WON'})
    good['settled_at'] = '2026-12-01T00:00:00Z'
    bad_date = dict(good, **({'day': '2026-12-01'} if domain == 'nba' else {'match_date': '2026-12-01'}))
    bad_settlement = dict(good, settled_at='2026-12-02T00:00:01Z')
    raw = ''.join(json.dumps(r) + '\n' for r in (good, bad_date, bad_settlement)).encode()
    split.export_dev(tmp_path, domain, raw)
    assert split.read_dev(tmp_path, domain) == [good]
    path = tmp_path / 'learning/splits' / (domain + '.dev.json')
    raw = json.dumps([bad_date]).encode()
    path.write_bytes(raw)
    path.with_suffix('.sha256').write_text(hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match='invalid dev corpus'):
        split.read_dev(tmp_path, domain)


def test_no_split_preserves_legacy_and_partial_split_fails_closed(tmp_path):
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split({}, tmp_path, 'au', 'a' * 64)
    seal = tmp_path / 'learning/splits/au.sha256'
    seal.parent.mkdir(parents=True)
    seal.write_text('a' * 64)
    with pytest.raises(ValueError, match='unavailable or invalid'):
        registry.validate_proposal_split({}, tmp_path, 'au', 'a' * 64)


def test_cli_uses_only_sealed_keys_not_catalog(tmp_path, monkeypatch):
    source, target = tmp_path / 'source', tmp_path / 'target'
    split.freeze_split(source, 'au', ['2024-01-01'], 'official', {})
    monkeypatch.setattr(split.corpus_paths, 'meeting_dirs', lambda *a: pytest.fail('catalog was read'))
    monkeypatch.setattr(sys, 'argv', ['learning_split.py', 'freeze', '--domain', 'au', '--control-root', str(target), '--source-control-root', str(source)])
    assert split.main() == 0
    assert split.read_split(target, 'au')['keys'] == ['2024-01-01']


def test_proposal_binds_to_actual_sealed_dev_sha(tmp_path, monkeypatch):
    from test_learning_proposer import prepare, _stub_freeze
    base = prepare(tmp_path, sealed=False)
    split.freeze_split(tmp_path, 'au', ['2026-06-01'], 'official', {})
    sha = split.export_dev(tmp_path, 'au', base.read_bytes())
    path = tmp_path / 'learning/splits/au.dev.json'
    config_path = tmp_path / 'learning/power_config.json'
    config = json.loads(config_path.read_text())
    config['au'].update(base=str(path), sha256='f' * 64)
    config_path.write_text(json.dumps(config))
    now = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)
    proposal = proposer.propose('2026Q3', 'au', root=tmp_path, now=now)[0]
    assert proposal['status'] == 'power_profile_missing'
    assert sha != 'f' * 64


def test_freeze_inventory_only_sealed_existing_domain_proposals(tmp_path):
    def proposal(quarter, domain, name, content, sealed=True):
        path = tmp_path / 'learning/proposals' / quarter / domain / (name + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        if sealed:
            path.with_suffix('.sha256').write_text(digest)
        return digest
    old = proposal('2026Q1', 'au', 'old', b'old')
    proposal('2026Q1', 'au', 'unsealed', b'unsealed', False)
    proposal('2026Q1', 'hkjc', 'other', b'other')
    manifest = split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    new = proposal('2026Q2', 'au', 'new', b'new')
    assert manifest['exempt_proposals'] == [old]
    assert split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {}) == manifest
    assert registry.validate_proposal_split({}, tmp_path, 'au', old) is None
    with pytest.raises(ValueError, match='split required'):
        registry.validate_proposal_split({}, tmp_path, 'au', new)


def test_freeze_refuses_mismatched_proposal_seal(tmp_path):
    path = tmp_path / 'learning/proposals/2026Q1/au/old.json'
    path.parent.mkdir(parents=True)
    path.write_text('original')
    path.with_suffix('.sha256').write_text('0' * 64)
    with pytest.raises(ValueError, match='proposal seal mismatch'):
        split.freeze_split(tmp_path, 'au', ['2024-01-01'], 'test', {})
    assert not (tmp_path / 'learning/splits/au.json').exists()


def test_nba_missing_ledger_does_not_stop_later_settlements(tmp_path, monkeypatch):
    dashboard = split._REPO / 'Horse_Racing_Dashboard'
    monkeypatch.syspath_prepend(str(dashboard))
    from backend.services import nba_tracking as tracking
    root = tmp_path / 'tracking'
    for day in ('2026-11-20', '2026-11-21', '2026-11-22'):
        (root / (day + ' NBA Analysis')).mkdir(parents=True)
    ledger = tmp_path / 'market' / 'ledger'
    ledger.mkdir(parents=True)
    row = {'target_date': '2026-11-22', 'row_type': 'settlement', 'outcome': 'hit', 'game_tag': 'game'}
    (ledger / '2026-11-22.jsonl').write_text(json.dumps(row) + '\n')
    monkeypatch.setenv('WONGCHOI_NBA_MARKET_LEDGER_ROOT', str(ledger.parent))
    monkeypatch.setattr(tracking, '_tracking_roots', lambda repo: [root])
    monkeypatch.setattr(tracking, '_verified_settlement', lambda row: True)
    monkeypatch.setattr(tracking, '_key', lambda tag, row: (tag, 'player', 'market'))
    monkeypatch.setattr(tracking, 'verified_published_reports', lambda *a, **kw: [])
    monkeypatch.setattr(tracking, '_firewall', lambda: None)
    monkeypatch.setattr(tracking, '_featured_records', lambda day, picks, actuals, sources: list(actuals.values()))
    assert split._nba_records() == [row]


def test_au_dates_use_matched_races_not_other_venue(tmp_path):
    root = tmp_path / 'au'
    rows = ['Date,Track,Race,Pos,Horse']
    for day, venue in [('2026-08-05', 'Alpha'), ('2026-08-06', 'Alpha'), ('2026-08-07', 'Other')]:
        meeting = root / (day + ' Alpha Race 1-1')
        meeting.mkdir(parents=True)
        logic = {'race_analysis': {'race_number': 1, 'venue': 'Alpha'},
                 'horses': {str(i): {'horse_name': 'Horse' + str(i)} for i in range(1, 5)}}
        (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic))
        rows.extend(f'{day},{venue},1,{i},Horse{i}' for i in range(1, 5))
    (root / 'AU_Historical_Raw_Race_Results.csv').write_text('\n'.join(rows))
    keys, summary = split.contract_dates('au', root)
    assert summary['date_index_sha256'] == split._keys_hash(keys)
    assert keys == ['2026-08-05']


def test_au_date_index_excludes_invalid_official_results(tmp_path):
    from au_eval import date_partitions
    root = tmp_path / 'au'
    rows = ['Date,Track,Race,Pos,Horse']
    dates = [f'2026-08-{day:02d}' for day in range(5, 12)]
    races = []
    for index, day in enumerate(dates):
        meeting = root / (day + ' Alpha Race 1-1')
        meeting.mkdir(parents=True)
        horses = {str(i): {'horse_name': f'Horse{i}'} for i in range(1, 8)}
        (meeting / 'Race_1_Logic.json').write_text(json.dumps({
            'race_analysis': {'race_number': 1, 'venue': 'Alpha'}, 'horses': horses}))
        positions = range(4, 8) if index == 0 else range(1, 8)
        rows.extend(f'{day},Alpha,1,{i},Horse{i}' for i in positions)
        if index:
            races.append({'date': day})
    (root / 'AU_Historical_Raw_Race_Results.csv').write_text('\n'.join(rows))
    keys, summary = split.contract_dates('au', root)
    indexes, _ = date_partitions(races)
    assert keys == [races[i]['date'] for i in indexes]
    assert 'eligible_dates' not in summary


def test_au_four_days_last_only_one_matching_runner(tmp_path):
    from au_eval import date_partitions
    from au_archive_calibrator import load_historical_results, detect_meeting_track, choose_track_rows, normalize_horse_name, get_true_horse_name
    from au_dump_engine_leaves import MIN_LOADED_RUNNERS
    root = tmp_path / 'au'
    rows = ['Date,Track,Race,Pos,Horse']
    dates = [f'2026-08-{day:02d}' for day in range(5, 9)]
    logics = []
    for index, day in enumerate(dates):
        meeting = root / (day + ' Alpha Race 1-1')
        meeting.mkdir(parents=True)
        horses = {str(i): {'horse_name': f'Horse{i}'} for i in range(1, 5)}
        if index == 3:
            horses = {str(i): {'horse_name': 'Horse1' if i == 1 else f'Other{i}'} for i in range(1, 5)}
        logic = {'race_analysis': {'race_number': 1, 'venue': 'Alpha'}, 'horses': horses}
        (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic))
        rows.extend(f'{day},Alpha,1,{i},Horse{i}' for i in range(1, 5))
        logics.append((day, meeting, logic))
    results_file = root / 'AU_Historical_Raw_Race_Results.csv'
    results_file.write_text('\n'.join(rows))
    official = load_historical_results(results_file)
    races = []
    for day, meeting, logic in logics:
        matched = choose_track_rows(official.get((day, 1), []), detect_meeting_track(meeting, logic))
        lookup = {normalize_horse_name(row['horse_slug']) for row in matched}
        if sum(normalize_horse_name(get_true_horse_name(h)) in lookup for h in logic['horses'].values()) >= MIN_LOADED_RUNNERS:
            races.append({'date': day})
    indexes, _ = date_partitions(races)
    keys, summary = split.contract_dates('au', root)
    assert keys == [races[i]['date'] for i in indexes] == dates[:2]
    assert summary['eligibility_read'] == 'minimal fields for official loader rule; holdout content not retained'
    assert dates[2] not in json.dumps(summary) and dates[3] not in json.dumps(summary)


def test_interrupted_publication_retries(tmp_path, monkeypatch):
    original = split.os.replace
    def interrupted(src, dst):
        if str(dst).endswith('nba.sha256'):
            raise OSError('interrupted')
        return original(src, dst)
    monkeypatch.setattr(split.os, 'replace', interrupted)
    with pytest.raises(OSError, match='interrupted'):
        split.freeze_split(tmp_path, 'nba', ['a'], 'r', {})
    with pytest.raises(ValueError, match='seal missing'):
        split.read_split(tmp_path, 'nba')
    monkeypatch.setattr(split.os, 'replace', original)
    split.freeze_split(tmp_path, 'nba', ['a'], 'r', {})
    assert split.read_split(tmp_path, 'nba')['keys'] == ['a']


def test_v1_proposal_remains_bound(tmp_path):
    first = split.freeze_split(tmp_path, 'au', ['2026-08-05'], 'r', {})
    for ref in ({'domain': 'au', 'version': 1, 'keys_sha256': first['keys_sha256'], 'manifest_sha256': first['manifest_sha256']},
                {'domain': 'au', 'keys_sha256': first['keys_sha256']}):
        assert registry.validate_proposal_split({'split': ref}, tmp_path, 'au') == first
    with pytest.raises(ValueError, match='rotation not supported yet'):
        split.freeze_split(tmp_path, 'au', ['2026-08-06'], 'r', {}, new_version=True)

def test_hkjc_ignores_files_and_symlinked_directories(tmp_path):
    (tmp_path / '2021-01-01_file').write_text('x')
    (tmp_path / '2021-01-02_dir').mkdir()
    (tmp_path / '2021-01-03_link').symlink_to(tmp_path / '2021-01-02_dir')
    keys, _ = split.contract_dates('hkjc', tmp_path, win=('2020-09-01', '2024-07-31'))
    assert keys == ['2021-01-02']


def test_parallel_freezes_do_not_overwrite(tmp_path):
    import multiprocessing
    ctx = multiprocessing.get_context('fork')
    start = ctx.Event()
    queue = ctx.Queue()
    def writer(key):
        start.wait()
        try:
            value = split.freeze_split(tmp_path, 'nba', [key], 'r', {})
            queue.put(('ok', value['keys']))
        except FileExistsError:
            queue.put(('rejected', [key]))
    processes = [ctx.Process(target=writer, args=(key,)) for key in ('a', 'b')]
    for process in processes:
        process.start()
    start.set()
    results = [queue.get(timeout=15) for _ in processes]
    for process in processes:
        process.join(15)
        assert process.exitcode == 0
    assert sorted(status for status, _ in results) == ['ok', 'rejected']
    assert split.read_split(tmp_path, 'nba')['keys'] == next(keys for status, keys in results if status == 'ok')


def test_interrupted_dev_export_can_retry(tmp_path, monkeypatch):
    split.freeze_split(tmp_path, 'au', ['2026-08-05'], 'r', {})
    raw = json.dumps({'races': [{'date': '2026-08-05', 'meeting': '2026-08-05 A'}]}).encode()
    original = split.os.replace
    def interrupted(src, dst):
        if str(dst).endswith('au.dev.sha256'):
            raise OSError('interrupted')
        return original(src, dst)
    monkeypatch.setattr(split.os, 'replace', interrupted)
    with pytest.raises(OSError, match='interrupted'):
        split.export_dev(tmp_path, 'au', raw)
    with pytest.raises(FileNotFoundError):
        split.read_dev(tmp_path, 'au')
    monkeypatch.setattr(split.os, 'replace', original)
    split.export_dev(tmp_path, 'au', raw)
    assert len(split.read_dev(tmp_path, 'au')) == 1
