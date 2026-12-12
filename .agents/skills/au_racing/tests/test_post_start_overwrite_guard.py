import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claw_sportsbet_form as claw


def test_started_meeting_is_not_overwritten(tmp_path):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    card = tmp_path / f'{day[5:]} Race 1 Racecard.md'
    card.write_text('pre-race')
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': time.time() - 1}}))
    with pytest.raises(ValueError, match='refusing to overwrite'):
        claw.write_meeting([], tmp_path, day, 'Test')
    assert card.read_text() == 'pre-race'


def test_missing_timetable_fails_closed(tmp_path):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    (tmp_path / f'{day[5:]} Race 1 Formguide.md').write_text('pre-race')
    with pytest.raises(ValueError, match='reliable timetable'):
        claw.write_meeting([], tmp_path, day, 'Test')


def _race(number, barrier):
    return (number, {'meta': {'distance': 1200}, 'overview': {1: {'name': 'Horse'}}},
            [{'name': 'Horse', 'barrier': barrier, 'runs': []}])


def test_started_race_preserved_and_future_race_updated(tmp_path):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    cards = [tmp_path / f'{day[5:]} Race {n} Racecard.md' for n in (1, 2)]
    for card in cards:
        card.write_text('pre-race')
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': time.time() - 10, '2': time.time() + 3600}}))
    claw.write_meeting([_race(1, 3), _race(2, 7)], tmp_path, day, 'Test', record_first_seen=False)
    assert cards[0].read_text() == 'pre-race'
    assert 'Horse (7)' in cards[1].read_text()


def test_missing_race_schedule_preserves_that_race(tmp_path):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    cards = [tmp_path / f'{day[5:]} Race {n} Racecard.md' for n in (1, 2)]
    for card in cards:
        card.write_text('pre-race')
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'2': time.time() + 3600}}))
    claw.write_meeting([_race(1, 3), _race(2, 7)], tmp_path, day, 'Test', record_first_seen=False)
    assert cards[0].read_text() == 'pre-race'
    assert 'Horse (7)' in cards[1].read_text()


def test_post_race_page_blocks_even_with_future_schedule(tmp_path):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    card = tmp_path / f'{day[5:]} Race 1 Racecard.md'
    card.write_text('pre-race')
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': time.time() + 3600}}))
    race = _race(1, 3)
    race[2][0]['runs'] = [{'header': {'date': datetime.strptime(day, '%Y-%m-%d').strftime('%d/%m/%Y')}, 'pos': '1'}]
    with pytest.raises(ValueError, match='refusing to overwrite'):
        claw.write_meeting([race], tmp_path, day, 'Test', record_first_seen=False)
    assert card.read_text() == 'pre-race'


def test_race_start_is_rechecked_before_each_write(tmp_path, monkeypatch):
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    cards = [tmp_path / f'{day[5:]} Race {n} Racecard.md' for n in (1, 2)]
    for card in cards:
        card.write_text('pre-race')
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': 200, '2': 200}}))
    calls = iter([100, 100, 100, 201])
    monkeypatch.setattr(claw.time, 'time', lambda: next(calls, 201))
    result = claw.write_meeting([_race(1, 3), _race(2, 7)], tmp_path, day, 'Test', record_first_seen=False)
    assert 'Horse (3)' in cards[0].read_text()
    assert cards[1].read_text() == 'pre-race'
    assert result['updated_races'] == [1]


def test_ra_limits_writes_to_allowed_races(tmp_path, monkeypatch):
    import ra_fields
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'2': time.time() + 3600}}))
    cards = [tmp_path / f'12_12 Race {n} Racecard.md' for n in (1, 2)]
    for card in cards:
        card.write_text('1. Horse (3)\nTrainer: A | Rating: -\n')
    monkeypatch.setattr(ra_fields, 'meetings_for', lambda *args: [{'venue': 'Test', 'key': 'k'}])
    monkeypatch.setattr(ra_fields, 'acceptances', lambda *args: {1: {'runners': [{'horse': 'Horse', 'hcp_rating': 70}]}})
    ra_fields.apply_to_meeting(tmp_path, day, 'Test', fetcher=object(), allowed_races={2})
    assert 'Rating: -' in cards[0].read_text()
    assert 'Rating: 70' in cards[1].read_text()


def test_ra_crosses_jump_during_fetch_blocks_rebuild(tmp_path, monkeypatch):
    import ra_fields
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    card = tmp_path / '12-12 Race 2 Racecard.md'
    original = '1. Horse (3)\nTrainer: A | Rating: -\n'
    card.write_text(original)
    (tmp_path / 'Race_Start_Times.json').write_text(json.dumps({'races': {'2': 200}}))
    updated = {2}  # claw completed while the race was still future
    monkeypatch.setattr(ra_fields, 'meetings_for', lambda *args: [{'venue': 'Test', 'key': 'k'}])
    monkeypatch.setattr(ra_fields, 'acceptances', lambda *args: {2: {'runners': [{'horse': 'Horse', 'hcp_rating': 70}]}})
    monkeypatch.setattr(ra_fields.time, 'time', lambda: 201)
    ra_fields.apply_to_meeting(tmp_path, day, 'Test', fetcher=object(), allowed_races=updated)
    assert card.read_text() == original
    assert 2 not in updated  # the scheduler's full-meeting gate sees it as protected
