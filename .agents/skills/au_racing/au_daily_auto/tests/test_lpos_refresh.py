import json
import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as schedule
import au_mobile_sectionals as mobile


def test_new_matching_prerace_page_triggers_only_before_jump(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    folder = tmp_path / f'{now.date()} Randwick Race 1-8'
    folder.mkdir()
    logic = folder / 'Race_1_Logic.json'
    logic.write_text('{}')
    old = (now - timedelta(minutes=5)).timestamp()
    os.utime(logic, (old, old))
    timetable = folder / 'Race_Start_Times.json'
    timetable.write_text(json.dumps({'venue': 'Randwick', 'races': {'1': (now + timedelta(hours=1)).isoformat()}}))
    page = {'race': 1, 'venue': 'Randwick', 'fetched_at': (now - timedelta(minutes=1)).isoformat()}
    monkeypatch.setattr(mobile, 'load_prerace', lambda *a, **kw: [page])
    assert schedule.has_new_lpos_snapshot(folder)
    page['venue'] = 'Elsewhere'
    assert not schedule.has_new_lpos_snapshot(folder)
    page['venue'] = 'Randwick'
    timetable.write_text(json.dumps({'venue': 'Randwick', 'races': {'1': (now - timedelta(hours=1)).isoformat()}}))
    assert not schedule.has_new_lpos_snapshot(folder)


def test_lpos_tag_changes_publication_fingerprint():
    horse = {'horse_number': 1, 'analysis_summary': {'tags': {'good': []}}}
    entry = {'races_by_analyst': {'au': [{'race_number': 1, 'horses': [horse]}]}}
    before = schedule.race_content_fingerprint(entry)
    horse['analysis_summary']['tags']['good'].append({'label': '末段扣位 Lpos 1（+1 分）', 'why': 'forward'})
    assert schedule.race_content_fingerprint(entry) != before


def test_whole_meeting_rescore_rejects_started_or_unknown_race(tmp_path):
    now = datetime.now(timezone.utc)
    (tmp_path / 'Race_1_Logic.json').write_text('{}')
    (tmp_path / 'Race_2_Logic.json').write_text('{}')
    times = tmp_path / 'Race_Start_Times.json'
    times.write_text(json.dumps({'races': {'1': (now - timedelta(minutes=1)).isoformat(),
                                             '2': (now + timedelta(hours=1)).isoformat()}}))
    assert not schedule.meeting_safe_to_rescore(tmp_path)
    times.write_text(json.dumps({'races': {'1': (now + timedelta(hours=1)).isoformat()}}))
    assert not schedule.meeting_safe_to_rescore(tmp_path)
    times.write_text(json.dumps({'races': {'1': (now + timedelta(hours=1)).isoformat(),
                                             '2': (now + timedelta(hours=2)).isoformat()}}))
    assert schedule.meeting_safe_to_rescore(tmp_path)


def test_null_start_and_write_guard(tmp_path, monkeypatch):
    import pytest
    from au_refresh_guard import check_refresh_write
    path = tmp_path / 'Race_1_Logic.json'
    path.write_text('old')
    times = tmp_path / 'Race_Start_Times.json'
    times.write_text(json.dumps({'races': {'1': None}}))
    assert not schedule.meeting_safe_to_rescore(tmp_path)
    monkeypatch.setenv('WC_AU_REFRESH_GUARD', '1')
    with pytest.raises(RuntimeError):
        check_refresh_write(path)
    times.write_text(json.dumps({'races': {'1': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}}))
    check_refresh_write(path)
    times.write_text(json.dumps({'races': {'1': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}}))
    with pytest.raises(RuntimeError):
        check_refresh_write(path)
    assert path.read_text() == 'old'
