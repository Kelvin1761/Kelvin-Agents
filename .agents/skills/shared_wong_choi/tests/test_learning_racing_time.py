from datetime import datetime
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
