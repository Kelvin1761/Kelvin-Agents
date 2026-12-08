from datetime import datetime
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_racing_time as times


def test_registration_and_witness_boundaries():
    decision = '2026-12-08T03:00:00Z'
    start = '2026-12-08T04:00:00Z'
    assert times.valid_witness(decision, decision, start, registered_at='2026-12-08T02:59:59Z')
    assert not times.valid_witness(decision, decision, start, registered_at=decision)
    assert not times.valid_witness(decision, start, start, registered_at='2026-12-08T02:59:59Z')
    assert not times.valid_witness(decision, decision, start, cutoff=decision)
    assert not times.valid_witness('2026-12-08T03:00:00', decision, start)


def test_utc_order_across_midnight_and_daylight_saving():
    sydney = ZoneInfo('Australia/Sydney')
    assert times.valid_witness(datetime(2026, 10, 4, 1, 59, tzinfo=sydney),
                               '2026-10-03T16:00:00Z', '2026-10-03T16:01:00Z',
                               registered_at='2026-10-03T15:58:00Z')


def test_sealed_times_require_matching_decision_and_first_race():
    decision = '2026-12-08T02:00:00Z'
    doc = {'decision_at': decision, 'missing': [], 'races': {'1': '2026-12-08T03:00:00Z',
                                              '2': '2026-12-08T04:00:00Z'}}
    raw = json.dumps(doc).encode()
    start, cutoff = times.sealed_race_times(raw, decision, 2)
    assert start.isoformat() == '2026-12-08T04:00:00+00:00'
    assert cutoff.isoformat() == '2026-12-08T03:00:00+00:00'
    assert times.sealed_race_times(raw, '2026-12-08T02:01:00Z', 2) is None
    assert times.sealed_race_times(b'{"status":"unavailable"}', decision, 2) is None
    assert times.sealed_race_times(b'{"races":{},"races":{}}', decision, 2) is None
    del doc['races']['1']
    doc['missing'] = ['1']
    assert times.sealed_race_times(json.dumps(doc).encode(), decision, 2) is None


def test_cutoff_is_earliest_and_incomplete_timetable_rejected():
    doc = {'decision_at': '2026-12-08T01:00:00Z', 'missing': [],
           'races': {'2': '2026-12-08T04:00:00Z', '3': '2026-12-08T03:00:00Z'}}
    start, cutoff = times.sealed_race_times(json.dumps(doc).encode(), doc['decision_at'], 2)
    assert cutoff.hour == 3 and start.hour == 4
    doc['missing'] = ['1']
    assert times.sealed_race_times(json.dumps(doc).encode(), doc['decision_at'], 2) is None
