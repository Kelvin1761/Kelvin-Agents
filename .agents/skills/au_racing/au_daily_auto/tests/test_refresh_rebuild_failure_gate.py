from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

DAILY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAILY))
import au_daily_schedule as S  # noqa: E402
import au_race_versions  # noqa: E402


class RunLog:
    def __init__(self):
        self.data = {key: [] for key in ['scratchings_detected', 'track_changes_detected', 'races_updated', 'analysis_changes']}
        self.warnings = []
        self.events = []

    def warn(self, text):
        self.warnings.append(text)

    def step(self, *args, **kwargs):
        self.events.append(('step', args, kwargs))

    def meeting(self, *args, **kwargs):
        self.events.append(('meeting', args, kwargs))


def _state(numbers):
    return {1: {'going': 'Good 4', 'field': list(numbers),
                'jockeys': {n: 'Fixture Rider' for n in numbers},
                'barriers': {n: n for n in numbers}}}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_race_bundle(folder: Path, rno: int, *, tag: str, going: str = 'Good 4',
                       day: str = '2026-08-05', horses: tuple[str, ...] = ('1', '2')) -> dict[str, Path]:
    mm_dd = day[5:]
    files = {
        f'{mm_dd} Race {rno} Racecard.md': f'RACE {rno} — 1200m\n1. Horse {rno} {tag} (1)\n',
        f'{mm_dd} Race {rno} Formguide.md': f'RACE {rno} — 1200m\n[1] Horse {rno} {tag} (1)\n',
        f'{mm_dd} Race {rno} Facts.md': f'# Facts R{rno} {tag}\n### 馬號 1 — Horse {rno} {tag}\n',
        f'Race_{rno}_Logic.json': json.dumps({
            'race_analysis': {'race_number': rno, 'going': going},
            'horses': {
                h: {
                    'horse_name': f'Horse {rno}-{h} {tag}',
                    'jockey': 'Fixture Rider',
                    'barrier': h,
                    'python_auto': {
                        'ability_score': 70.0,
                        'score_provenance': {'form_score': 'recent_form+class_weighted'},
                    },
                }
                for h in horses
            },
        }),
        f'Race_{rno}_Auto_Analysis.md': f'# R{rno} Analysis {tag}\n',
        f'Race_{rno}_Auto_Scoring.csv': (
            'race_number,rank,horse_number,horse_name,grade,ability_score\n'
            f'{rno},1,1,Horse {rno}-1 {tag},A,70.0\n'
        ),
    }
    paths = {}
    for name, content in files.items():
        path = folder / name
        path.write_text(content, encoding='utf-8')
        paths[name] = path
    return paths


def _staged_runner(race_id_to_no: dict[str, int], *, tag: str = 'new', day: str = '2026-08-05',
                   fail_orch_races: dict[int, int] | None = None,
                   fail_claw_races: dict[int, int] | None = None,
                   going: str = 'Good 4'):
    fail_orch_races = fail_orch_races or {}
    fail_claw_races = fail_claw_races or {}

    def _run(cmd, **kwargs):
        script = Path(cmd[1])
        if script == S.CLAW:
            out_dir = Path(cmd[cmd.index('--out-dir') + 1])
            rid = cmd[cmd.index('--races') + 1]
            rno = race_id_to_no[rid]
            if rno in fail_claw_races:
                return (fail_claw_races[rno], 'extract failed')
            mm_dd = day[5:]
            (out_dir / f'{mm_dd} Race {rno} Racecard.md').write_text(f'RACE {rno} {tag}\n', encoding='utf-8')
            (out_dir / f'{mm_dd} Race {rno} Formguide.md').write_text(f'FG {rno} {tag}\n', encoding='utf-8')
            return (0, f'extract completed\nAU_UPDATED_RACES=[{rno}]')
        if script == S.AU_ORCH:
            stage = Path(cmd[2])
            cards = list(stage.glob('* Race * Racecard.md'))
            assert len(cards) == 1
            rno = int(cards[0].name.split(' Race ')[1].split(' ')[0])
            if rno in fail_orch_races:
                return (fail_orch_races[rno], 'scoring failed')
            _write_race_bundle(stage, rno, tag=tag, going=going, day=day, horses=('1',))
            return (0, 'scoring completed')
        if script == S.AU_AUTO_ORCH:
            logic_path = Path(cmd[2])
            rno = int(logic_path.name.split('_')[1])
            if rno in fail_orch_races:
                return (fail_orch_races[rno], 'rescore failed')
            stage = logic_path.parent
            _write_race_bundle(stage, rno, tag=tag, going=going, day=day, horses=('1', '2'))
            return (0, 'rescore completed')
        raise AssertionError(f'unexpected cmd: {cmd}')

    return _run


@pytest.mark.parametrize("returncode", [1, 2, 124])
def test_rebuild_returns_failure_after_successful_extract_failed_scoring(tmp_path, returncode):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({
        'races': {'1': '2999-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'}
    }))
    old_files = _write_race_bundle(folder, 1, tag='old')
    before = {name: _sha(path) for name, path in old_files.items()}
    log = RunLog()
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1, '457': 2}, fail_orch_races={1: returncode})
    with patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, 'run_cmd', side_effect=runner):
        assert S.rebuild_meeting_from_cache(log, folder, 'fixture', 'Good 4', target_races=[1]) is False
    assert any(f'rc={returncode}' in message for message in log.warnings)
    assert {name: _sha(path) for name, path in old_files.items()} == before


def test_failed_field_refresh_does_not_record_rescored_or_successful_update(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': '2999-01-01T00:00:00+00:00'}}))
    old = folder / 'Race_1_Logic.json'
    old.write_text(json.dumps({'horses': {'1': {'horse_name': 'First'}, '2': {'horse_name': 'Second'}}}))
    original = old.read_bytes()
    log = RunLog()
    stored, live = _state(['1', '2']), _state(['1'])
    with patch.object(S, 'stored_race_state', return_value=stored), \
         patch.object(S, 'live_race_state', return_value=(live, 'Good 4')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'record_odds_snapshot') as after_snapshot, \
         patch.object(S, 'top_picks_snapshot', return_value={}), \
         patch.object(S, 'rebuild_meeting_from_cache', return_value=False):
        with pytest.raises(S.TemporaryFailure, match='重建出賽名單失敗'):
            S.refresh_one_meeting(log, folder, {})
    assert not log.data['races_updated'] and not log.data['analysis_changes']
    assert not any(e[0] == 'meeting' and e[1][1] == 'rescored' for e in log.events)
    after_snapshot.assert_not_called()
    assert old.read_bytes() == original


def test_successful_rebuild_still_returns_success(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({
        'races': {'1': '2999-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'}
    }))
    _write_race_bundle(folder, 1, tag='old')
    _write_race_bundle(folder, 2, tag='old')
    log = RunLog()
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1, '457': 2}, tag='new')
    with patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, 'run_cmd', side_effect=runner):
        assert S.rebuild_meeting_from_cache(log, folder, 'fixture', 'Good 4') is True
    assert not log.warnings
    assert 'new' in (folder / 'Race_1_Auto_Analysis.md').read_text(encoding='utf-8')
    assert 'new' in (folder / 'Race_2_Auto_Analysis.md').read_text(encoding='utf-8')
    rows = list(csv.DictReader((folder / 'Meeting_Auto_Scoring.csv').open(encoding='utf-8')))
    assert [r['race_number'] for r in rows] == ['1', '2']
    assert all('new' in r['horse_name'] for r in rows)


def test_actual_refresh_and_rebuild_chain_propagates_failure(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': '2999-01-01T00:00:00+00:00'}}))
    old = folder / 'Race_1_Logic.json'
    old.write_text(json.dumps({'race_analysis': {'going': 'Good 4'},
                              'horses': {n: {'horse_name': n, 'jockey': 'Fixture Rider', 'barrier': n}
                                         for n in ['1', '2']}}))
    original = old.read_bytes()
    log = RunLog()
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    with patch.object(S, 'live_race_state', return_value=(_state(['1']), 'Good 4')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'record_odds_snapshot') as after_snapshot, \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, 'run_cmd', side_effect=[(0, 'extract completed\nAU_UPDATED_RACES=[1]'), (1, 'scoring failed')]) as commands:
        with pytest.raises(S.TemporaryFailure, match='重建出賽名單失敗'):
            S.refresh_one_meeting(log, folder, {})
    assert commands.call_count == 2
    assert not log.data['races_updated'] and not log.data['analysis_changes']
    assert not any(e[0] == 'meeting' and e[1][1] == 'rescored' for e in log.events)
    after_snapshot.assert_not_called()
    assert old.read_bytes() == original


def test_unchanged_meeting_still_records_going_audit(tmp_path):
    # 2026-11-01 Albany：早更核實場地冇變，冇重評分，但體檢要見到 audit。
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': '2999-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'}}))
    for rno, going in ((1, 'Soft 5'), (2, 'Good 4')):
        (folder / f'Race_{rno}_Logic.json').write_text(json.dumps(
            {'race_analysis': {'race_number': rno, 'going': going}, 'horses': {}}))
    log = RunLog()
    stored = {1: {'going': 'Soft 5', 'field': []}, 2: {'going': 'Good 4', 'field': []}}
    with patch.object(S, 'stored_race_state', return_value=stored), \
         patch.object(S, 'diff_race_state', return_value={}), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'run_cmd') as commands, \
         patch.object(S, 'live_race_state', return_value=({1: {}, 2: {}}, 'Soft 5')):
        assert S.refresh_one_meeting(log, folder, {}) is False
    commands.assert_not_called()
    audit = json.loads((folder / 'Race_1_Logic.json').read_text())['race_analysis']['going_refresh']
    assert log.data['display_odds'] == {str(folder): [1, 2]}
    assert audit['applied'] == 'Soft 5' and audit['changed'] is False and audit['rescored'] is False
    # 存檔場地同核實值唔一樣嘅場次唔准靜靜蓋，要留俾重評分路徑。
    assert 'going_refresh' not in json.loads((folder / 'Race_2_Logic.json').read_text())['race_analysis']
    assert ('meeting', (folder.name, 'unchanged')) in [(e[0], e[1]) for e in log.events]


def test_partial_rebuild_does_not_process_protected_race(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    r1_files = _write_race_bundle(folder, 1, tag='protected')
    r2_files = _write_race_bundle(folder, 2, tag='old')
    # Missing timetable -> fail closed for both races, zero subprocess calls, zero byte writes.
    before = {name: _sha(path) for name, path in {**r1_files, **r2_files}.items()}
    log = RunLog()
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    with patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings') as ra, \
         patch.object(S, 'run_cmd') as command:
        assert S.rebuild_meeting_from_cache(log, folder, 'fixture', 'Good 4') is False
    ra.assert_not_called()
    command.assert_not_called()
    assert {name: _sha(path) for name, path in {**r1_files, **r2_files}.items()} == before


def test_unchanged_going_preserves_started_and_unknown_races(tmp_path):
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {
        '1': '2000-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'}}))
    paths = [tmp_path / f'Race_{n}_Logic.json' for n in (1, 2, 3)]
    for path in paths:
        path.write_text(json.dumps({'race_analysis': {'going': 'Good 4'}}))
    original = [path.read_bytes() for path in paths]
    assert S.confirm_unchanged_going(tmp_path, 'Good 4') == [2]
    assert paths[0].read_bytes() == original[0]
    assert paths[2].read_bytes() == original[2]
    assert paths[1].read_bytes() != original[1]


def test_unchanged_going_rechecks_before_replace(tmp_path):
    path = tmp_path / 'Race_1_Logic.json'
    path.write_text(json.dumps({'race_analysis': {'going': 'Good 4'}}))
    original = path.read_bytes()
    with patch.object(S, '_race_is_future', side_effect=[True, False]):
        assert S.confirm_unchanged_going(tmp_path, 'Good 4') == []
    assert path.read_bytes() == original
    assert not (tmp_path / 'Race_1_Logic.json.tmp').exists()


def test_mixed_meeting_per_race_refresh_preserves_started_sha256_merges_csv_and_seals_per_race(tmp_path, monkeypatch):
    monkeypatch.setattr(au_race_versions, 'INDEX_PATH', tmp_path / 'versions.sqlite')
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({
        'venue': 'Fixture',
        'races': {'1': '2000-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'},
    }))
    r1_files = _write_race_bundle(folder, 1, tag='started_old')
    r2_files = _write_race_bundle(folder, 2, tag='future_old')
    (folder / 'Meeting_Auto_Scoring.csv').write_text(
        'race_number,rank,horse_number,horse_name,grade,ability_score\n'
        '1,1,1,Horse 1-1 started_old,A,70.0\n'
        '2,1,1,Horse 2-1 future_old,A,70.0\n',
        encoding='utf-8',
    )
    # Pre-existing morning snapshot (must remain untouched byte-for-byte)
    old_snap = folder / '_prediction_snapshots' / '20260805T000000.000000+0000-oldsnap00000'
    old_snap.mkdir(parents=True)
    (old_snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-08-05T00:00:00+00:00'}), encoding='utf-8')
    (old_snap / 'Race_1_Auto_Scoring.csv').write_text(r1_files['Race_1_Auto_Scoring.csv'].read_text(), encoding='utf-8')
    (old_snap / 'Race_2_Auto_Scoring.csv').write_text(r2_files['Race_2_Auto_Scoring.csv'].read_text(), encoding='utf-8')
    r1_before = {name: _sha(path) for name, path in r1_files.items()}
    old_snap_before = {p.name: _sha(p) for p in old_snap.iterdir()}

    log = S.RunLog('morning', date(2026, 8, 5), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1]}
    live = {
        1: {'going': 'Good 4', 'field': ['1'], 'jockeys': {'1': 'Fixture Rider'}, 'barriers': {'1': '1'}},
        2: {'going': 'Good 4', 'field': ['1'], 'jockeys': {'1': 'Fixture Rider'}, 'barriers': {'1': '1'}},
    }
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1, '457': 2}, tag='midday_new')
    with patch.object(S, 'live_race_state', return_value=(live, 'Good 4')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'record_betfair_prices', return_value=0), \
         patch.object(S, 'record_odds_snapshot', return_value=2), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, 'run_cmd', side_effect=runner):
        assert S.refresh_one_meeting(log, folder, {}) is True

    # 1. Started race files + old snapshot untouched (exact SHA-256)
    assert {name: _sha(path) for name, path in r1_files.items()} == r1_before
    assert {p.name: _sha(p) for p in old_snap.iterdir()} == old_snap_before
    # 2. Future race files updated
    assert 'midday_new' in (folder / 'Race_2_Auto_Analysis.md').read_text(encoding='utf-8')
    # 3. Meeting_Auto_Scoring.csv merges R1 old rows + R2 new rows
    merged_rows = list(csv.DictReader((folder / 'Meeting_Auto_Scoring.csv').open(encoding='utf-8')))
    assert [(r['race_number'], r['horse_name']) for r in merged_rows] == [
        ('1', 'Horse 1-1 started_old'),
        ('2', 'Horse 2-1 midday_new'),
    ]
    # 4. Pure started skip is NOT partial -> finish_run returns EXIT_OK
    assert not any(m.get('status') == 'refresh_deferred' for m in log.data['meetings_processed'])
    assert log.data['per_race_refreshed'][folder.name] == [1, 2]
    with patch.object(S, 'close_browser'):
        assert S.finish_run(log, dashboard_ok=True, hard_temporary=False) == S.EXIT_OK

    # 5. Per-race snapshot sealing: seals ONLY R2, leaves old snapshot untouched
    with patch.object(S, 'record_prediction_decision_if_configured',
                      return_value={'status': 'appended', 'prediction_id': 'pred-r2'}):
        assert S.step_prediction_evidence(log, [folder]) is True
    assert {p.name: _sha(p) for p in old_snap.iterdir()} == old_snap_before
    snaps = sorted(p for p in (folder / '_prediction_snapshots').iterdir() if p.is_dir())
    assert len(snaps) == 2
    new_snap = next(p for p in snaps if p != old_snap)
    manifest = json.loads((new_snap / 'manifest.json').read_text(encoding='utf-8'))
    sealed_names = {item['name'] for item in manifest['files']}
    assert 'Race_2_Logic.json' in sealed_names and 'Race_2_Auto_Scoring.csv' in sealed_names
    assert 'Race_1_Logic.json' not in sealed_names and 'Meeting_Auto_Scoring.csv' not in sealed_names
    assert json.loads((new_snap / 'Race_Snapshot_Scope.json').read_text(encoding='utf-8')) == {'race': 2, 'scope': 'per_race'}


def test_pure_started_meeting_refresh_skip_is_normal_ok(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({
        'races': {'1': '2000-01-01T00:00:00+00:00', '2': '2000-01-01T01:00:00+00:00'},
    }))
    r1 = _write_race_bundle(folder, 1, tag='started')
    r2 = _write_race_bundle(folder, 2, tag='started')
    before = {name: _sha(path) for name, path in {**r1, **r2}.items()}
    log = S.RunLog('morning', date(2026, 8, 5), tmp_path / 'run.json', notify=False)
    live = {
        1: {'going': 'Soft 5', 'field': ['1'], 'jockeys': {'1': 'Fixture Rider'}, 'barriers': {'1': '1'}},
        2: {'going': 'Soft 5', 'field': ['1'], 'jockeys': {'1': 'Fixture Rider'}, 'barriers': {'1': '1'}},
    }
    metadata = {'meetingId': '123', 'races': ['456', '457'], 'date': '2026-08-05'}
    with patch.object(S, 'live_race_state', return_value=(live, 'Soft 5')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'record_betfair_prices', return_value=0), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'run_cmd') as commands:
        assert S.refresh_one_meeting(log, folder, {}) is False
    commands.assert_not_called()
    assert {name: _sha(path) for name, path in {**r1, **r2}.items()} == before
    assert any(m.get('status') == 'refresh_skipped_started' for m in log.data['meetings_processed'])
    with patch.object(S, 'close_browser'):
        assert S.finish_run(log, dashboard_ok=True, hard_temporary=False) == S.EXIT_OK


def test_crossing_start_time_during_rebuild_skips_commit_and_keeps_old_files(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-1'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': '2999-01-01T00:00:00+00:00'}}))
    r1 = _write_race_bundle(folder, 1, tag='original')
    before = {name: _sha(path) for name, path in r1.items()}
    log = RunLog()
    report = {}
    metadata = {'meetingId': '123', 'races': ['456'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1}, tag='late_new')
    with patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, '_race_is_future', side_effect=[True, False]), \
         patch.object(S, 'run_cmd', side_effect=runner):
        assert S.rebuild_meeting_from_cache(log, folder, 'fixture', 'Good 4', target_races=[1], report=report) is True
    assert report['crossed_start'] == [1] and report['updated'] == [] and report['failed'] == []
    assert {name: _sha(path) for name, path in r1.items()} == before
    assert not list(tmp_path.glob(f'.{folder.name}.*'))


def test_replace_failure_mid_commit_rolls_back_all_race_files(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-1'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': '2999-01-01T00:00:00+00:00'}}))
    r1 = _write_race_bundle(folder, 1, tag='original')
    before = {name: _sha(path) for name, path in r1.items()}
    log = RunLog()
    report = {}
    metadata = {'meetingId': '123', 'races': ['456'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1}, tag='new_broken')
    real_replace = os.replace
    calls = {'n': 0}

    def flaky_replace(src, dst):
        calls['n'] += 1
        if calls['n'] == 3:
            raise OSError('simulated replace error')
        return real_replace(src, dst)

    with patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'warm_people_pages'), \
         patch.object(S, 'apply_ra_ratings'), \
         patch.object(S, 'run_cmd', side_effect=runner), \
         patch.object(S.os, 'replace', side_effect=flaky_replace):
        assert S.rebuild_meeting_from_cache(log, folder, 'fixture', 'Good 4', target_races=[1], report=report) is False
    assert report['failed'] == [1] and report['updated'] == []
    assert {name: _sha(path) for name, path in r1.items()} == before
    assert not list(tmp_path.glob(f'.{folder.name}.*'))


def test_mixed_meeting_unknown_start_or_failed_unstarted_still_marks_partial(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    folder = tmp_path / '2026-08-05 Fixture Race 1-3'
    folder.mkdir()
    # R1 started, R2 future, R3 missing start time (unknown)
    (folder / 'Race_Start_Times.json').write_text(json.dumps({
        'races': {'1': '2000-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00'},
    }))
    r1 = _write_race_bundle(folder, 1, tag='r1_old')
    r2 = _write_race_bundle(folder, 2, tag='r2_old')
    r3 = _write_race_bundle(folder, 3, tag='r3_old')
    r1_before = {name: _sha(path) for name, path in r1.items()}
    r3_before = {name: _sha(path) for name, path in r3.items()}
    log = S.RunLog('morning', date(2026, 8, 5), tmp_path / 'run.json', notify=False)
    log.data.setdefault('per_race_refreshed', {})[folder.name] = [3]
    live = {
        1: {'going': 'Soft 5', 'field': ['1', '2'], 'jockeys': {'1': 'Fixture Rider', '2': 'Fixture Rider'}, 'barriers': {'1': '1', '2': '2'}},
        2: {'going': 'Soft 5', 'field': ['1', '2'], 'jockeys': {'1': 'Fixture Rider', '2': 'Fixture Rider'}, 'barriers': {'1': '1', '2': '2'}},
        3: {'going': 'Soft 5', 'field': ['1', '2'], 'jockeys': {'1': 'Fixture Rider', '2': 'Fixture Rider'}, 'barriers': {'1': '1', '2': '2'}},
    }
    metadata = {'meetingId': '123', 'races': ['456', '457', '458'], 'date': '2026-08-05'}
    runner = _staged_runner({'456': 1, '457': 2, '458': 3}, tag='soft5_new', going='Soft 5')
    with patch.object(S, 'live_race_state', return_value=(live, 'Soft 5')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'load_mapping', return_value={'fixture': metadata}), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=3), \
         patch.object(S, 'record_betfair_prices', return_value=0), \
         patch.object(S, 'record_odds_snapshot', return_value=3), \
         patch.object(S, 'run_cmd', side_effect=runner):
        assert S.refresh_one_meeting(log, folder, {}) is True
    assert log.data['per_race_refreshed'][folder.name] == [2, 3]
    assert {name: _sha(path) for name, path in r1.items()} == r1_before
    assert {name: _sha(path) for name, path in r3.items()} == r3_before
    assert 'soft5_new' in (folder / 'Race_2_Auto_Analysis.md').read_text(encoding='utf-8')
    assert any(m.get('status') == 'refresh_deferred' for m in log.data['meetings_processed'])
    with patch.object(S, 'close_browser'):
        assert S.finish_run(log, dashboard_ok=True, hard_temporary=False) == S.EXIT_TEMPORARY


def test_commit_rechecks_during_replacements_and_restores(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'; stage.mkdir()
    files = {}
    for name in ('a', 'b'):
        (tmp_path / name).write_text('old')
        (stage / name).write_text('new')
        files[name] = stage / name
    checks = iter([True, True, False])
    monkeypatch.setattr(S, '_race_is_future', lambda *args: next(checks))
    monkeypatch.setattr(S, '_race_start_status', lambda *args: 'started')
    assert S._commit_race_files(tmp_path, 1, files, stage / 'backup') == 'crossed_start'
    assert [(tmp_path / n).read_text() for n in files] == ['old', 'old']


def test_committed_backup_cleanup_failure_is_warning(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'; stage.mkdir()
    (tmp_path / 'a').write_text('old')
    (stage / 'a').write_text('new')
    monkeypatch.setattr(S, '_race_is_future', lambda *args: True)
    monkeypatch.setattr(S.shutil, 'rmtree', lambda *a, **kw: (_ for _ in ()).throw(OSError('injected')))
    messages = []
    monkeypatch.setattr(S, 'log', messages.append)
    assert S._commit_race_files(tmp_path, 1, {'a': stage / 'a'}, stage / 'backup') == 'committed'
    assert (tmp_path / 'a').read_text() == 'new'
    assert not list(tmp_path.glob('.race-transaction-*.json'))
    assert list(tmp_path.glob('.race-backup-*'))
    assert any('injected' in msg for msg in messages)


def test_committed_backup_cleanup_and_logging_failure(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'; stage.mkdir()
    (tmp_path / 'a').write_text('old')
    (stage / 'a').write_text('new')
    monkeypatch.setattr(S, '_race_is_future', lambda *args: True)
    def fail(*args, **kwargs):
        raise OSError('injected')
    monkeypatch.setattr(S.shutil, 'rmtree', fail)
    monkeypatch.setattr(S, 'log', fail)
    assert S._commit_race_files(tmp_path, 1, {'a': stage / 'a'}, stage / 'backup') == 'committed'
    assert (tmp_path / 'a').read_text() == 'new'


def test_interrupted_rollback_retains_journal_and_recovers(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'; stage.mkdir()
    for name in ('a', 'b'):
        (tmp_path / name).write_text('old')
        (stage / name).write_text('new')
    monkeypatch.setattr(S, '_race_is_future', lambda *args: True)
    real = S.os.replace
    def broken(src, dst):
        if Path(src).name in ('b', '.restore-a'):
            raise OSError('injected')
        return real(src, dst)
    monkeypatch.setattr(S.os, 'replace', broken)
    with pytest.raises(OSError):
        S._commit_race_files(tmp_path, 1, {n: stage / n for n in ('a', 'b')}, stage / 'backup')
    assert list(tmp_path.glob('.race-transaction-*.json'))
    assert list(tmp_path.glob('.race-backup-*'))
    monkeypatch.setattr(S.os, 'replace', real)
    S._recover_meeting_journals(tmp_path)
    assert [(tmp_path / n).read_text() for n in ('a', 'b')] == ['old', 'old']
    assert not list(tmp_path.glob('.race-transaction-*.json'))


def test_unreadable_updated_csv_refuses_merge(tmp_path):
    meeting = tmp_path / 'Meeting_Auto_Scoring.csv'
    meeting.write_text('race_number,horse_name\n1,Old\n')
    (tmp_path / 'Race_1_Auto_Scoring.csv').write_bytes(b'\xff')
    with pytest.raises(S.TemporaryFailure):
        S._merge_meeting_scoring_csv(tmp_path, updated_races={1})
    assert 'Old' in meeting.read_text()


def test_process_death_journal_restores_on_next_start(tmp_path, monkeypatch):
    stage = tmp_path / 'stage'; stage.mkdir()
    for name in ('a', 'b'):
        (tmp_path / name).write_text('old')
        (stage / name).write_text('new')
    monkeypatch.setattr(S, '_race_is_future', lambda *args: True)
    real = S.os.replace
    def interrupted(src, dst):
        if Path(src) == stage / 'b':
            raise KeyboardInterrupt()
        return real(src, dst)
    monkeypatch.setattr(S.os, 'replace', interrupted)
    with pytest.raises(KeyboardInterrupt):
        S._commit_race_files(tmp_path, 1, {n: stage / n for n in ('a', 'b')}, stage / 'backup')
    assert (tmp_path / 'a').read_text() == 'new'
    monkeypatch.setattr(S.os, 'replace', real)
    S._recover_meeting_journals(tmp_path)
    assert [(tmp_path / n).read_text() for n in ('a', 'b')] == ['old', 'old']


def test_synthetic_refresh_does_not_rescore_equivalent_going(tmp_path):
    folder = tmp_path / '2026-08-05 Devonport Race 1-1'
    folder.mkdir()
    stored, live = _state(['1']), _state(['1'])
    stored[1]['going'] = 'Synthetic'
    live[1]['going'] = 'Good 3'
    log = RunLog()
    with patch.object(S, 'stored_race_state', return_value=stored), \
         patch.object(S, 'live_race_state', return_value=(live, 'Good 3')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=1), \
         patch.object(S, 'record_betfair_prices'), \
         patch.object(S, '_odds_stamps', return_value={}), \
         patch.object(S, 'lpos_races_needing_rescore', return_value=[]), \
         patch.object(S, 'confirm_unchanged_going', return_value=[1]) as confirm, \
         patch.object(S, '_rescore_races_isolated') as rescore:
        assert S.refresh_one_meeting(log, folder, {'2026-08-05': {'Devonport': {'going': 'Good 3'}}}) is False
    confirm.assert_called_once_with(folder, 'Synthetic')
    rescore.assert_not_called()
    assert not log.data['track_changes_detected']


def test_synthetic_unchanged_audit_and_real_going_change(tmp_path):
    folder = tmp_path / '2026-08-05 Devonport Race 1-1'
    folder.mkdir()
    path = folder / 'Race_1_Logic.json'
    path.write_text(json.dumps({'race_analysis': {'going': 'Synthetic'}}))
    with patch.object(S, '_race_is_future', return_value=True):
        assert S.confirm_unchanged_going(folder, 'Good 3') == [1]
        assert S.confirm_unchanged_going(folder, 'Soft 5') == []
    audit = json.loads(path.read_text())['race_analysis']['going_refresh']
    assert audit['applied'] == 'Synthetic' and not audit['rescored']
    assert S.normalise_synthetic_going('Randwick', 'Good 3') == 'Good 3'
    assert S.normalise_synthetic_going('Devonport', 'Soft 5') == 'Soft 5'


def test_synthetic_unknown_previous_is_not_confirmed(tmp_path):
    folder = tmp_path / '2026-08-05 Devonport Race 1-1'
    folder.mkdir()
    path = folder / 'Race_1_Logic.json'
    path.write_text(json.dumps({'race_analysis': {'going': 'Unknown'}}))
    before = path.read_bytes()
    with patch.object(S, '_race_is_future', return_value=True):
        assert S.confirm_unchanged_going(folder, 'Good 3') == []
    assert path.read_bytes() == before


@pytest.mark.parametrize('trigger', ['field', 'lpos'])
def test_mixed_refresh_audits_only_unchanged_future_races(tmp_path, trigger):
    folder = tmp_path / '2026-08-05 Devonport Race 1-3'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {
        '1': '2999-01-01T00:00:00+00:00', '2': '2999-01-01T00:00:00+00:00',
        '3': '2000-01-01T00:00:00+00:00'}}))
    for n in (1, 2, 3):
        _write_race_bundle(folder, n, tag='old', going='Synthetic')
    protected = (folder / 'Race_3_Logic.json').read_bytes()
    stored = {n: {'going': 'Synthetic', 'field': ['1', '2'], 'jockeys': {}, 'barriers': {}} for n in (1, 2, 3)}
    live = {n: {'going': 'Good 3', 'field': ['1', '2'], 'jockeys': {}, 'barriers': {}} for n in (1, 2, 3)}
    if trigger == 'field':
        live[1]['field'] = ['1']
    report = {'updated': [], 'skipped_started': [], 'crossed_start': [], 'unknown': [], 'failed': [1]}
    with patch.object(S, 'stored_race_state', return_value=stored), \
         patch.object(S, 'live_race_state', return_value=(live, 'Good 3')), \
         patch.object(S, 'mapping_key_for', return_value='fixture'), \
         patch.object(S, 'market_drift'), patch.object(S, 'record_odds_from_cache', return_value=3), \
         patch.object(S, 'record_betfair_prices'), patch.object(S, '_odds_stamps', return_value={}), \
         patch.object(S, 'lpos_races_needing_rescore', return_value=[1] if trigger == 'lpos' else []), \
         patch.object(S, 'top_picks_snapshot', return_value={}), \
         patch.object(S, 'rebuild_meeting_from_cache', return_value=False), \
         patch.object(S, '_rescore_races_isolated', return_value=report):
        with pytest.raises(S.TemporaryFailure):
            S.refresh_one_meeting(RunLog(), folder, {})
    assert 'going_refresh' not in json.loads((folder / 'Race_1_Logic.json').read_text())['race_analysis']
    assert 'going_refresh' in json.loads((folder / 'Race_2_Logic.json').read_text())['race_analysis']
    assert (folder / 'Race_3_Logic.json').read_bytes() == protected


@pytest.mark.parametrize("missing_side", ["live", "stored"])
def test_incomplete_meeting_still_processes_available_races(tmp_path, missing_side):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    for n in (1, 2):
        (folder / f'08-05 Race {n} Racecard.md').write_text('fixture')
    both = {1: _state(['1'])[1], 2: _state(['2'])[1]}
    stored = {2: both[2]} if missing_side == 'stored' else both
    live = {2: both[2]} if missing_side == 'live' else both
    log = RunLog()
    with patch.object(S, 'stored_race_state', return_value=stored), \
         patch.object(S, 'live_race_state', return_value=(live, 'Good 4')), \
         patch.object(S, '_race_start_status', return_value='future'), \
         patch.object(S, 'market_drift', side_effect=RuntimeError('processed')):
        with pytest.raises(RuntimeError, match='processed'):
            S.refresh_one_meeting(log, folder, {})
    assert log._refresh_status[folder] == 'incomplete'


@pytest.mark.parametrize('status,complete', [('future', False), ('unknown', False),
                                               ('started', True), ('abandoned', True)])
def test_completeness_boundary_and_retry(tmp_path, status, complete):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    for n in (1, 2):
        (folder / f'08-05 Race {n} Racecard.md').write_text('fixture')
    both = {1: _state(['1'])[1], 2: _state(['2'])[1]}
    log = RunLog()
    with patch.object(S, 'stored_race_state', return_value=both), \
         patch.object(S, 'live_race_state', side_effect=[({2: both[2]}, 'Good 4'), (both, 'Good 4')]), \
         patch.object(S, '_race_start_status', return_value=status), \
         patch.object(S, 'market_drift'), \
         patch.object(S, 'record_odds_from_cache', return_value=2), \
         patch.object(S, 'record_betfair_prices'), \
         patch.object(S, 'lpos_races_needing_rescore', return_value=[]), \
         patch.object(S, 'confirm_unchanged_going', return_value=[]):
        S.refresh_one_meeting(log, folder, {})
        assert log._refresh_status[folder] == ('complete' if complete else 'incomplete')
        S.refresh_one_meeting(log, folder, {})
        assert log._refresh_status[folder] == 'complete'


def test_refresh_exception_keeps_incomplete(tmp_path):
    folder = tmp_path / '2026-08-05 Fixture Race 1-2'
    folder.mkdir()
    log = RunLog()
    log._refresh_status = {folder: 'complete'}
    with patch.object(S, 'stored_race_state', return_value=_state(['1'])), \
         patch.object(S, 'live_race_state', return_value=(_state(['1']), 'Good 4')), \
         patch.object(S, 'market_drift', side_effect=RuntimeError('processed')):
        with pytest.raises(RuntimeError, match='processed'):
            S.refresh_one_meeting(log, folder, {})
    assert log._refresh_status[folder] == 'incomplete'


def test_morning_refresh_passes_timetable_venue_to_fetcher(tmp_path):
    from au_horse_meetings import active_race_plan
    folder = tmp_path / '2026-11-17 Esperance Race 1-7'
    meta = {'date': '2026-11-17', 'slug': 'esperance_bay',
            'meetingId': '456227', 'races': ['3475113']}
    runlog = RunLog()
    runlog.site_refusing = False
    def fetch(*args, **kwargs):
        assert active_race_plan.get()['venue'] == 'Esperance'
        raise S.TemporaryFailure('測試完成')
    with patch.object(S, 'mapping_key_for', return_value=folder.name), \
         patch.object(S, 'load_mapping', return_value={folder.name: meta}), \
         patch.object(S, 'fetch_page', side_effect=fetch):
        with pytest.raises(S.TemporaryFailure, match='測試完成'):
            S.live_race_state(runlog, folder)
    assert active_race_plan.get() is None
