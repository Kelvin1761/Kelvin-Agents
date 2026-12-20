"""A live pre-race writer should not block a guaranteed dormant intraday run."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_daily_schedule as schedule

SYDNEY = ZoneInfo('Australia/Sydney')


@pytest.mark.parametrize("hour,minute,wait,dormant", [
    (0, 45, 900, False), (2, 0, 900, False), (2, 1, 900, True),
    (11, 40, 900, True), (11, 44, 900, True), (11, 45, 900, False),
    (11, 50, 0, True), (12, 0, 0, False), (19, 0, 900, False),
    (22, 1, 900, False), (23, 59, 900, False), (8, 5, 3601, False),
    (8, 5, -1, False), (8, 5, float("nan"), False),
])
def test_dormant_proof_across_all_venues(hour, minute, wait, dormant):
    at = datetime(2026, 12, 20, hour, minute, tzinfo=SYDNEY)
    assert schedule._intraday_must_be_dormant(at, wait) is dormant
    assert schedule._intraday_must_be_dormant(at.astimezone(timezone.utc), wait) is dormant


def test_uncertain_clock_keeps_original_lock_path():
    assert not schedule._intraday_must_be_dormant(datetime(2026,12,20,9,0), 900)
    fall = datetime(2026,4,5,2,50,fold=0,tzinfo=SYDNEY)
    assert not schedule._intraday_must_be_dormant(fall, 900)
    assert not schedule._intraday_must_be_dormant(datetime(2026,10,4,1,59,tzinfo=SYDNEY),900)


def test_precheck_has_no_intersection_with_active_windows():
    day = datetime(2026, 12, 20, tzinfo=SYDNEY)
    active = set()
    for i in range(1440):
        at = day + timedelta(minutes=i)
        if any(schedule.intraday_window(Path(name), at=at) for name in (
                "2026-12-20_ShaTin", "2026-12-20_HappyValley", "2026-12-19_HappyValley")):
            active.add(i)
    assert 120 in active and 720 in active and 705 not in active
    for i in range(1440):
        if schedule._intraday_must_be_dormant(day + timedelta(minutes=i), 900):
            assert not active.intersection(range(i, i + 16))


@pytest.mark.parametrize('changes,expect_lock', [
    ([],False), (['--force'], True), (['--meeting-url','https://example.invalid/'], True),
    (['--mode','lineup'], True), (['--mode','recovery'], True)])
def test_only_plain_intraday_can_return_early(tmp_path, monkeypatch, capsys, changes, expect_lock):
    monkeypatch.setattr(schedule,'now_local',lambda:datetime(2026,12,20,11,40,tzinfo=SYDNEY))
    monkeypatch.setattr(schedule,'LOCK_WAIT_SECONDS',900)
    monkeypatch.setattr(schedule,'_PRERACE_STEPS',[])
    monkeypatch.setattr(schedule,'_CONTROL_OUTCOME',{})
    def attempted(*_args):
        raise AssertionError("lock path used")
    monkeypatch.setattr(schedule,'_acquire_lock',attempted)
    filename=tmp_path/'unsaved/state.json'
    args=['--control-json','--state-file',str(filename),'--mode','intraday',*changes]
    if expect_lock:
        with pytest.raises(AssertionError,match='lock path used'):
            schedule.main(args)
    else:
        assert schedule.main(args)==schedule.EXIT_OK
        assert not filename.parent.exists()
        assert json.loads(capsys.readouterr().out)=={
            'mode':'intraday','status':'dormant','reason':'no_intraday_meeting','exit_code':0}
