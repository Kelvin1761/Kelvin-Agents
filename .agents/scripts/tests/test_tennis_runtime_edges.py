"""Synthetic isolation and timing checks for tennis night diagnostics."""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime_health as health

SYD = ZoneInfo('Australia/Sydney')


def _night(slot, deploy='{"status":"deployed"}', extra=()):
    messages = [f'Starting NIGHT {slot} for 2026-12-20. run_source=launchd mode=night',
                'Analysis complete. matches=8', *extra, f'Dashboard deploy: {deploy}',
                f'NIGHT {slot}: done, +0 精選']
    hour = int(slot[:2])
    return ''.join(f'[2026-12-19T{hour:02d}:{i:02d}:00+11:00] {msg}\n'
                   for i, msg in enumerate(messages))


def test_after_23_slot_gets_one_hour_across_midnight():
    latest = {'start': datetime(2026, 12, 18, 23, tzinfo=SYD).timestamp()}
    assert not health._missed_daily_slot('tennis', '23:00', latest,
                                         datetime(2026, 12, 19, 23, 59, tzinfo=SYD).timestamp())
    assert health._missed_daily_slot('tennis', '23:00', latest,
                                     datetime(2026, 12, 20, 0, 0, tzinfo=SYD).timestamp())


def test_23_slot_grace_on_both_sydney_dst_transition_weekends():
    for night in (datetime(2026, 4, 4, 23, tzinfo=SYD), datetime(2026, 10, 3, 23, tzinfo=SYD)):
        latest = {'start': (night - timedelta(days=1)).timestamp()}
        assert not health._missed_daily_slot('tennis', '23:00', latest, (night + timedelta(minutes=59)).timestamp())
        assert health._missed_daily_slot('tennis', '23:00', latest, (night + timedelta(hours=1)).timestamp())


def test_bad_unrelated_timestamp_does_not_erase_both_nights(tmp_path):
    (tmp_path / 'tennis_daily_schedule.log').write_text(
        '[broken-clock] unrelated line\n' + _night('21:00') + _night('23:00'))
    now = datetime(2026, 12, 20, 8, tzinfo=SYD).timestamp()
    assert [item['status'] for item in health.tennis_nights(now, directory=tmp_path)] == ['ok', 'ok']


def test_bad_deployment_invalidates_only_its_own_night(tmp_path):
    (tmp_path / 'tennis_daily_schedule.log').write_text(_night('21:00') + _night('23:00', '{broken'))
    now = datetime(2026, 12, 20, 8, tzinfo=SYD).timestamp()
    early, late = health.tennis_nights(now, directory=tmp_path)
    assert early['status'] == 'ok'
    assert late['status'] == 'error' and late['runtime']['code'] == 'night_partial'


def test_later_smaller_warning_does_not_reduce_earlier_source_failure(tmp_path):
    warnings = ['WARNING: 2 source(s) failed: some source', 'WARNING: 1 source(s) failed: another source']
    (tmp_path / 'tennis_daily_schedule.log').write_text(_night('23:00', extra=warnings))
    now = datetime(2026, 12, 20, 8, tzinfo=SYD).timestamp()
    late = health.tennis_nights(now, directory=tmp_path)[1]
    assert late['status'] == 'warn' and late['runtime']['source_issues'] >= 2


def test_malformed_quality_does_not_mask_the_other_night(tmp_path):
    import json
    history = tmp_path / "tennis_daily_schedule.log"
    now = datetime(2026, 12, 20, 8, tzinfo=SYD).timestamp()
    base = {"date": "2026-12-20"}
    for values in ({}, {"quality": {}}, {"quality": {"state": "bogus", "predicted": 4}}):
        record = "HEALTH_JSON " + json.dumps({**base, **values})
        history.write_text(_night("21:00", extra=[record]) + _night("23:00"))
        early, late = health.tennis_nights(now, directory=tmp_path)
        assert early["runtime"]["code"] == "night_unverified" and late["status"] == "ok"
    history.write_text(_night("21:00", extra=["HEALTH_JSON " + "["*2000]) + _night("23:00"))
    early, late = health.tennis_nights(now, directory=tmp_path)
    assert early["runtime"]["code"] == "night_partial" and late["status"] == "ok"
