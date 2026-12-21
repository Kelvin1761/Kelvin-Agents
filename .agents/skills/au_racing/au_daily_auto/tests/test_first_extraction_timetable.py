"""The first extraction must provide this run's timetable to RA."""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S


@pytest.mark.parametrize('starts,expected', [
    ({'Fixture': {'races': {'1': 1800000000}, 'abandoned': []}}, True),
    ({'Other': {'races': {'1': 1800000000}, 'abandoned': []}}, False),
    ({}, False),
])
def test_first_extraction_writes_current_matching_times_before_ra(tmp_path, monkeypatch, starts, expected):
    log = MagicMock()
    log.site_refusing = False
    log.data = {'races_added': []}
    plan = {'venue': 'Fixture', 'races': ['123'], 'meetingId': '456',
            'slug': 'fixture', 'going': '', '_race_starts': starts}
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *args: None)
    monkeypatch.setattr(S, 'warm_race_pages', lambda *args: ['123'])
    monkeypatch.setattr(S, 'warm_people_pages', lambda *args, **kwargs: None)
    monkeypatch.setattr(S, 'warm_speedmap_pages', lambda *args: None)
    monkeypatch.setattr(S, '_claw_updated_races', lambda out: {1})
    folder = tmp_path / S.meeting_key('2026-12-19', 'Fixture', 1)

    def claw(*args, **kwargs):
        folder.mkdir()
        (folder / 'Meeting_Summary.md').write_text('extracted')
        return 0, 'extracted'

    monkeypatch.setattr(S, 'run_cmd', claw)
    ra = MagicMock(side_effect=RuntimeError('RA reached'))
    monkeypatch.setattr(S, 'apply_ra_ratings', ra)
    if expected:
        with pytest.raises(RuntimeError, match='RA reached'):
            S.analyse_one_meeting(log, '2026-12-19', plan)
        data = json.loads((folder / S.RACE_START_TIMES_FILE).read_text())
        assert data['venue'] == 'Fixture'
        assert data['races'] == {'1': 1800000000}
        assert ra.call_args.kwargs['allowed_races'] == {1}
        assert not log.data.get('timetables_changed')
    else:
        with pytest.raises(S.TemporaryFailure, match='官方開跑時間'):
            S.analyse_one_meeting(log, '2026-12-19', plan)
        ra.assert_not_called()
        assert not (folder / S.RACE_START_TIMES_FILE).exists()
        assert (folder / S.ANALYSIS_PENDING).exists()
        monkeypatch.setattr(S, 'find_meeting_dir', lambda *args: folder)
        monkeypatch.setattr(S, 'race_numbers', lambda *args: [1])
        log.site_refusing = True
        with pytest.raises(S.TemporaryFailure, match='時間表及 RA'):
            S.analyse_one_meeting(log, '2026-12-19', plan)
        ra.assert_not_called()


def test_no_empty_folder_when_extraction_fails(tmp_path, monkeypatch):
    log = MagicMock()
    log.site_refusing = False
    plan = {'venue': 'Fixture', 'races': ['123'], 'meetingId': '456',
            'slug': 'fixture', 'going': '', '_race_starts': {}}
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *args: None)
    monkeypatch.setattr(S, 'warm_race_pages', lambda *args: [])
    with pytest.raises(S.TemporaryFailure):
        S.analyse_one_meeting(log, '2026-12-19', plan)
    assert not list(tmp_path.iterdir())


def test_existing_stale_timetable_cannot_reach_ra_without_current_data(tmp_path, monkeypatch):
    folder = tmp_path / 'meeting'
    folder.mkdir()
    (folder / S.RACE_START_TIMES_FILE).write_text('{"races":{"1":123}}')
    log = MagicMock()
    log.site_refusing = False
    plan = {'venue': 'Fixture', 'races': ['123'], 'meetingId': '456',
            'slug': 'fixture', 'going': '', '_race_starts': {}}
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *args: folder)
    monkeypatch.setattr(S, 'race_numbers', lambda *args: [])
    monkeypatch.setattr(S, 'warm_race_pages', lambda *args: ['123'])
    monkeypatch.setattr(S, 'warm_people_pages', lambda *args, **kwargs: None)
    monkeypatch.setattr(S, 'warm_speedmap_pages', lambda *args: None)
    monkeypatch.setattr(S, '_claw_updated_races', lambda out: {1})
    def claw(*args, **kwargs):
        (folder / 'Meeting_Summary.md').write_text('extracted')
        return 0, 'extracted'
    monkeypatch.setattr(S, 'run_cmd', claw)
    ra = MagicMock()
    monkeypatch.setattr(S, 'apply_ra_ratings', ra)
    with pytest.raises(S.TemporaryFailure, match='官方開跑時間'):
        S.analyse_one_meeting(log, '2026-12-19', plan)
    ra.assert_not_called()


@pytest.mark.parametrize("retry", [False, True])
def test_success_is_returned_for_publication_even_with_unchanged_times(tmp_path, monkeypatch, retry):
    from datetime import date

    day = date(2026, 12, 19)
    log = MagicMock()
    log.site_refusing = False
    log.data = {"races_added": []}
    venue = "Randwick"
    folder = tmp_path / S.meeting_key(day.isoformat(), venue, 1)
    times = {"races": {"1": 1797643200}, "abandoned": []}
    if retry:
        folder.mkdir()
        assert S.write_race_start_times(folder, venue, times)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "api_next_events", lambda log: [])
    def discover(log, target, starts, race_starts):
        race_starts[venue] = times
        return [venue]
    monkeypatch.setattr(S, "api_day_meetings", discover)
    monkeypatch.setattr(S, "fetch_date_index", lambda *_, **kwargs: {"randwick": {"races": ["123"], "meetingId": "456"}})
    monkeypatch.setattr(S, "warm_race_pages", lambda *_: ["123"])
    for name in ("warm_people_pages", "warm_speedmap_pages", "ensure_mapping", "record_betfair_prices"):
        monkeypatch.setattr(S, name, MagicMock())
    monkeypatch.setattr(S, "record_odds_snapshot", lambda *_: 1)
    def run(cmd, **kwargs):
        if cmd[1] == S.CLAW:
            folder.mkdir(exist_ok=True)
            (folder / "12-19 Race 1 Racecard.md").write_text("fixture")
            (folder / "Meeting_Summary.md").write_text("fixture")
            return 0, "AU_UPDATED_RACES=[1]"
        assert cmd[1] == S.AU_ORCH
        (folder / "Race_1_Auto_Analysis.md").write_text("scored")
        return 0, ""
    monkeypatch.setattr(S, "run_cmd", run)
    def check(*args, **kwargs):
        assert json.loads((folder / S.RACE_START_TIMES_FILE).read_text())["races"] == times["races"]
        assert not log.data.get("timetables_changed")
    monkeypatch.setattr(S, "apply_ra_ratings", check)
    queue = []
    assert S.step_analyse_next_day(log, day, target_day=day.isoformat(), on_complete=queue.append) == [folder]
    assert queue == [folder]
    assert log.data["races_added"][0]["complete"]
