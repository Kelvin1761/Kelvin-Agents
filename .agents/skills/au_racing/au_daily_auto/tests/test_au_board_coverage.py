"""The denominator is a same-day full card; NextEvents alone is partial."""
import copy
from datetime import datetime
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as schedule
import au_board_coverage as coverage
import au_healthcheck as health

DAY = '2026-12-20'
START = int(datetime(2026, 12, 20, 12, tzinfo=ZoneInfo(schedule.TIMEZONE)).timestamp())


def make_card():
    events = [{'raceNumber': n, 'id': 400 + n, 'statusCode': 'A', 'startTime': START + n * 1200}
              for n in (1, 2)]
    meeting = {'name': 'Mount Gambier', 'regionName': 'Australia', 'events': events}
    return {'dates': [{'meetingDate': START, 'sections': [
        {'raceType': 'horse', 'meetings': [meeting]},
        {'raceType': 'harness', 'meetings': [copy.deepcopy(meeting)]}]}]}


@pytest.fixture
def board(tmp_path, monkeypatch):
    import wongchoi_paths
    full = make_card()
    event = full['dates'][0]['sections'][0]['meetings'][0]
    venue = 'Mt Gambier'
    meta = dict(date=DAY, region='au', venue=venue)
    listing = [{'race_number': n, 'start_time': START+n*1200,
                'horses': [{'horse_number': k, 'horse_name': v} for k, v in ((1, 'ONE'), (3, 'Three'))]} for n in (1, 2)]
    live = {'meetings': [meta], 'races': {DAY+'|'+venue: {'meeting': meta, 'races_by_analyst': {'Kelvin': listing}}}}
    folder = tmp_path / f'{DAY} {venue} Race 1-2'
    folder.mkdir()
    for n in (1, 2):
        (folder / f'A Race {n} Racecard.md').write_text(
            '1. One (檔位 5)\n2. Two status:Scratched\n3. Three\n')
        (folder / f'Race_{n}_Auto_Scoring.csv').write_text(f'race_number,horse_number,horse_name\n{n},1,One\n{n},3,Three\n')
        (folder / f'Race_{n}_Auto_Analysis.md').write_text('synthetic')
    starts = schedule.au_race_start_times(full)['Mount Gambier']
    (folder / schedule.RACE_START_TIMES_FILE).write_text(json.dumps(
        dict(starts, venue=venue, source='sportsbet-allracing')))
    called = []

    def grab(runlog, day, *, observation):
        called.append('all')
        observation.update(full)
        return schedule.au_thoroughbred_meetings(full)

    def read():
        called.append('live')
        return live

    def quality(day, *, payload):
        assert payload is live
        return [], []

    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    monkeypatch.setattr(health, 'run_in_progress', lambda: False)
    monkeypatch.setattr(health, 'corpus_column_advisories', lambda: [])
    monkeypatch.setattr(health, 'quality_issues', quality)
    monkeypatch.setattr(health, 'read_live_dashboard', read)
    monkeypatch.setattr(schedule, 'api_next_events', lambda runlog: [])
    monkeypatch.setattr(schedule, 'api_day_meetings', grab)
    return full, event, live, listing, folder, called


def test_consistent_card_reads_once_and_normalises_existing_venue_aliases(board):
    *_, calls = board
    assert health.check(DAY)['state'] == 'ok'
    assert calls == ['live', 'all']


@pytest.mark.parametrize('kind', ['race_missing', 'wrong_race', 'duplicate_race', 'runner_missing',
                                  'runner_swapped', 'duplicate_runner', 'invalid_runner', 'wrong_time',
                                  'event_reassigned', 'one_price_no_horses', 'foreign_key',
                                  'local_wrong_number', 'local_missing', 'two_live_entries',
                                  'replaced', 'no_name', 'wrong_csv', 'duplicate_name', 'wrong_card'])
def test_missing_rows_or_substitutions_do_not_pass(board, kind):
    full, venue, board_data, rows, folder, _ = board
    if kind == 'race_missing': rows.pop()
    elif kind == 'wrong_race': rows[1]['race_number'] = 3
    elif kind == 'duplicate_race': rows[1]['race_number'] = 1
    elif kind == 'runner_missing': rows[0]['horses'].pop()
    elif kind == 'runner_swapped': rows[0]['horses'][1]['horse_number'] = 2
    elif kind == 'duplicate_runner': rows[0]['horses'][1]['horse_number'] = 1
    elif kind == 'invalid_runner': rows[0]['horses'][0]['horse_number'] = True
    elif kind == 'wrong_time': rows[0]['start_time'] += 1
    elif kind == 'event_reassigned': venue['events'][1]['id'] += 80
    elif kind == 'one_price_no_horses': rows[1]['horses'] = []
    elif kind == 'foreign_key': board_data['races']['wrong'] = board_data['races'].pop(DAY+'|Mt Gambier')
    elif kind == 'replaced': rows[0]['horses'][0]['horse_name'] = 'Different'
    elif kind == 'no_name': rows[0]['horses'][0]['horse_name'] = None
    elif kind == 'wrong_csv':
        (folder / 'Race_1_Auto_Scoring.csv').write_text('race_number,horse_number,horse_name\n1,1,Two\n1,3,Three\n')
    elif kind in ('duplicate_name', 'wrong_card'):
        name = 'THREE' if kind == 'duplicate_name' else 'Two'
        (folder / 'A Race 1 Racecard.md').write_text(f'1. {name}\n3. Three\n')
    elif kind == 'local_wrong_number':
        (folder / 'Race_1_Auto_Scoring.csv').write_text('race_number,horse_number\n1,1\n1,2\n')
    elif kind == 'local_missing': (folder / 'Race_1_Auto_Scoring.csv').unlink()
    elif kind == 'two_live_entries': board_data['meetings'].append(dict(board_data['meetings'][0]))
    assert health.check(DAY)['state'] in ('degraded', 'unknown')


@pytest.mark.parametrize('fault', ['empty_api', 'empty_dates', 'yesterday', 'missing_events', 'duplicate_id',
                                   'duplicate_meeting', 'wrong_domain', 'same_count_gap', 'untyped', 'absence'])
def test_unknown_schedule_cannot_report_all_clear(board, fault):
    full, venue, _, _, _, _ = board
    if fault == 'empty_api': full.clear()
    elif fault == 'empty_dates': full['dates'] = []
    elif fault == 'yesterday': full['dates'][0]['meetingDate'] -= 86400
    elif fault == 'missing_events': venue['events'] = []
    elif fault == 'duplicate_id': venue['events'][1]['id'] = venue['events'][0]['id']
    elif fault == 'duplicate_meeting': full['dates'][0]['sections'][0]['meetings'].append(venue)
    elif fault == 'wrong_domain': full['dates'][0]['sections'][0]['raceType'] = 'harness'
    elif fault == 'same_count_gap': venue['events'][1]['raceNumber'] = 3
    elif fault == 'untyped': venue['events'][1]['startTime'] = False
    elif fault == 'absence': venue.pop('regionName')
    assert health.check(DAY)['state'] == 'degraded'


def test_whole_unpublished_venue_keeps_recovery_path(board):
    _, _, live, _, _, _ = board
    live['meetings'].clear()
    live['races'].clear()
    result = health.check(DAY)
    assert result['state'] == 'unpublished' and result['publishable'] == ['Mount Gambier']


def test_partial_and_full_abandonments_do_not_report_missing_races(board):
    _, venue, live, rows, _, _ = board
    venue['events'][1]['statusCode'] = schedule.ABANDONED_STATUS
    rows.pop()
    assert health.check(DAY)['state'] == 'ok'
    venue['events'][0]['statusCode'] = schedule.ABANDONED_STATUS
    live['races'].clear()
    live['meetings'].clear()
    assert health.check(DAY)['state'] == 'ok'


def test_verified_no_local_events_distinct_from_missing_section(tmp_path):
    card = make_card()
    card['dates'][0]['sections'][0]['meetings'] = []
    assert coverage.roster(card, DAY) == {}
    assert coverage.compare(DAY, {}, {'races': {}}, tmp_path) == []
    card['dates'][0].pop('sections')
    with pytest.raises(coverage.Incomplete):
        coverage.roster(card, DAY)


@pytest.mark.parametrize("keep", ['empty', 'card', 'partial', 'complete', 'duplicate'])
def test_missing_live_with_local_directory(board, keep):
    _, _, live, _, folder, _ = board
    live['meetings'].clear()
    live['races'].clear()
    if keep == 'duplicate':
        (folder.parent / (DAY+' Mount Gambier')).mkdir()
    if keep in ('empty', 'card', 'partial', 'duplicate'):
        for f in folder.iterdir():
            if keep == 'empty' or ('_Auto_' in f.name and not (keep == 'partial' and 'Race_1_' in f.name)):
                f.unlink()
    result = health.check(DAY)
    if keep in ('empty', 'card'):
        assert result['state'] == 'unanalysed'
        assert result['unanalysed'] == ['Mount Gambier']
        assert result['publishable'] == []
    elif keep == 'complete':
        assert result['state'] == 'unpublished'
        assert result['publishable'] == ['Mount Gambier']
    else:
        assert result['state'] == 'degraded'
        assert result['publishable'] == []
        assert result.get('unanalysed', []) == []


def test_old_meeting_without_region_does_not_mask_a_current_data_gap(board):
    _, _, live, rows, _, _ = board
    live['meetings'].append({'date': '2026-12-19', 'venue': 'Old'})
    rows[0]['horses'].pop()
    assert health.check(DAY)['state'] == 'degraded'
    live['meetings'][-1]['date'] = DAY
    assert health.check(DAY)['state'] == 'unknown'


@pytest.mark.parametrize('artifact', ['Race_1_Auto_Scoring.csv.tmp', 'Race_1_Auto_Analysis.md.bak', 'Race_1_Auto_other.txt'])
def test_temporary_names_do_not_block_unanalysed(board, artifact):
    _, _, live, _, folder, _ = board
    live['meetings'].clear()
    live['races'].clear()
    for path in folder.iterdir():
        if '_Auto_' in path.name:
            path.unlink()
    (folder / artifact).write_text('incomplete')
    result = health.check(DAY)
    assert result['state'] == 'unanalysed' and result['unanalysed'] == ['Mount Gambier']
    assert result['publishable'] == []


@pytest.mark.parametrize('artifact', ['Race_1_Auto_Scoring.csv', 'Race_1_Auto_Analysis.md', 'Meeting_Auto_Scoring.csv'])
def test_canonical_partial_artifact_blocks_unanalysed(board, artifact):
    _, _, live, _, folder, _ = board
    live['meetings'].clear()
    live['races'].clear()
    for path in folder.iterdir():
        if '_Auto_' in path.name:
            path.unlink()
    (folder / artifact).write_text('partial')
    result = health.check(DAY)
    assert result['state'] == 'degraded' and result['publishable'] == []
    assert result.get('unanalysed', []) == []


@pytest.mark.parametrize('kind', ['directory', 'symlink', 'disappearing', 'unreadable'])
def test_unreliable_artifact_or_folder_cannot_allow_recovery(board, monkeypatch, kind):
    _, _, live, _, folder, _ = board
    live['meetings'].clear()
    live['races'].clear()
    for path in folder.iterdir():
        if '_Auto_' in path.name:
            path.unlink()
    target = folder / 'Race_1_Auto_Scoring.csv'
    if kind == 'directory': target.mkdir()
    elif kind == 'symlink': target.symlink_to(folder / 'absent')
    elif kind == 'disappearing':
        real = Path.iterdir
        def gone(path):
            if path == folder:
                raise FileNotFoundError('synthetic concurrent removal')
            return real(path)
        monkeypatch.setattr(Path, 'iterdir', gone)
    else:
        real = Path.iterdir
        def denied(path):
            if path == folder:
                raise PermissionError('synthetic denial')
            return real(path)
        monkeypatch.setattr(Path, 'iterdir', denied)
    result = health.check(DAY)
    assert result['state'] == 'degraded' and result['publishable'] == []
    assert result.get('unanalysed', []) == []


def test_other_regions_and_dates_do_not_mask_current_gap(board):
    _, _, live, rows, _, _ = board
    live['meetings'].extend([{'date': DAY, 'region': 'hkjc', 'venue': 'Other'},
                             {'date': '2026-12-19', 'venue': 'Old'}])
    rows[0]['horses'].pop()
    assert health.check(DAY)['state'] == 'degraded'


def test_concurrent_artifact_unlink_is_not_evidence_of_no_scores(board, monkeypatch):
    _, _, live, _, folder, _ = board
    live['meetings'].clear()
    live['races'].clear()
    target = folder / 'Race_1_Auto_Analysis.md'
    real = Path.lstat
    def disappearing(path, *args, **kwargs):
        if path == target:
            raise FileNotFoundError('synthetic race')
        return real(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'lstat', disappearing)
    result = health.check(DAY)
    assert result['state'] == 'degraded' and result['publishable'] == []
    assert result.get('unanalysed', []) == []


@pytest.mark.parametrize('empty_first', [True, False])
def test_two_local_directories_never_trigger_new_analysis_in_either_order(board, monkeypatch, empty_first):
    _, _, live, _, scored, _ = board
    live['meetings'].clear()
    live['races'].clear()
    empty = scored.parent / (DAY + ' Mount Gambier')
    empty.mkdir()
    normal = Path.iterdir
    def listing(path):
        if path == scored.parent:
            return iter([empty, scored] if empty_first else [scored, empty])
        return normal(path)
    monkeypatch.setattr(Path, 'iterdir', listing)
    result = health.check(DAY)
    assert result['state'] == 'degraded'
    assert not result['publishable'] and not result.get('unanalysed')


def test_abandoned_row_must_be_marked_or_absent(board):
    _, venue, _, rows, _, _ = board
    venue['events'][1]['statusCode'] = schedule.ABANDONED_STATUS
    assert health.check(DAY)['state'] == 'degraded'
    rows[1]['abandoned'] = True
    assert health.check(DAY)['state'] == 'degraded'  # contradictory start
    rows[1].pop('start_time')
    assert health.check(DAY)['state'] == 'ok'
    rows[1]['abandoned'] = 1
    assert health.check(DAY)['state'] == 'degraded'


def test_whole_abandoned_meeting_checks_any_rows_still_published(board):
    _, venue, _, rows, _, _ = board
    for e in venue['events']:
        e['statusCode'] = schedule.ABANDONED_STATUS
    assert health.check(DAY)['state'] == 'degraded'
    for row in rows:
        row['abandoned'] = True
        row.pop('start_time')
    assert health.check(DAY)['state'] == 'ok'
