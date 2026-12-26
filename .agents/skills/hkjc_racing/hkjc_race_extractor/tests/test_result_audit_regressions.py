import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))
import fast_extract_results as fer
import unified_reflector_core as core


def test_failure_does_not_hide_later_races():
    calls = []
    def fetch(date, race, venue):
        calls.append(race)
        return None if race == 2 else {'race_no': race, 'results': [{'pos': '1'}]}
    with pytest.raises(RuntimeError, match='2'):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=fetch, max_races=4, pause=0)
    assert calls == [1, 2, 3, 4]


def test_reject_url_folder_date_mismatch(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    with pytest.raises(SystemExit, match='日期'):
        core.infer_hkjc_date_and_venue(meeting, 'https://example.org/?RaceDate=2026/12/20')


def test_reject_multiple_local_results(tmp_path):
    for day in ('20', '26'):
        (tmp_path / f'2026-12-{day}_ShaTin_全日賽果.json').write_text('{}')
    with pytest.raises((RuntimeError, SystemExit)):
        core.find_existing_results_file('hkjc', tmp_path)


def test_reject_mismatched_result_content(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    result = meeting / '2026-12-26_ShaTin_全日賽果.json'
    result.write_text('{"1": {"racedate": "2026-12-20"}}')
    with pytest.raises(RuntimeError, match='日期'):
        core.find_existing_results_file('hkjc', meeting)


def test_empty_race_is_incomplete():
    with pytest.raises(RuntimeError, match='2'):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda d, n, v: {'results': [] if n == 2 else [{'pos': '1'}]}, max_races=4, pause=0)


def test_lowercase_url_date_rejected(tmp_path):
    with pytest.raises(SystemExit, match='日期'):
        core.infer_hkjc_date_and_venue(tmp_path / '2026-12-26_ShaTin', 'https://example.org/?racedate=2026/12/20')


def test_database_fallback_date_rejected(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    result = tmp_path / 'full_day_results.json'
    result.write_text('{"1": {"racedate": "2026-12-20"}}')
    monkeypatch.setattr(core, '_import_hkjc_review', lambda: {'find_meeting_results_file': lambda *a: result, 'get_season_results_roots': lambda: []})
    with pytest.raises(RuntimeError, match='日期'):
        core.find_existing_results_file('hkjc', meeting)


def test_official_inventory_not_just_logic_files(tmp_path):
    import json
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'meeting_date': '2026-12-26', 'expected_races': 4, 'races': [{'race': n} for n in range(1, 5)]}))
    for n in range(1, 4):
        (meeting / f'Race_{n}_Logic.json').write_text('{}')
    assert fer.meeting_race_count(meeting, '2026-12-26') == 4


def test_intraday_connection_failure_is_not_success():
    with pytest.raises(RuntimeError, match='1'):
        fer.extract_partial('2026-12-26', 'ShaTin', fetch=lambda *args: None, max_races=4)


def test_withdrawals_only_are_not_results():
    with pytest.raises(RuntimeError):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda *a: {'results': [{'pos': '退出'}]}, max_races=1, pause=0)


def test_readiness_cannot_hide_extra_logic(tmp_path):
    import json
    (tmp_path / 'Extraction_Readiness.json').write_text(json.dumps({'meeting_date': '2026-12-26', 'expected_races': 3, 'races': [{'race': n} for n in range(1, 4)]}))
    (tmp_path / 'Race_4_Logic.json').write_text('{}')
    with pytest.raises(ValueError):
        fer.meeting_race_count(tmp_path, '2026-12-26')
