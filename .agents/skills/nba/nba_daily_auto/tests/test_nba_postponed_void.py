from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_postponed_void import postponed_void


def test_boundary_and_final():
    tip = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert not postponed_void(tip + timedelta(hours=47), tip, False)
    assert postponed_void(tip + timedelta(hours=48), tip, False)
    assert not postponed_void(tip + timedelta(hours=48), tip, True)


def test_missing_invalid_and_naive_times_are_not_guessed():
    now = '2026-12-03T11:00:00+11:00'
    assert postponed_void(now, '2026-12-01T00:00:00Z', False)
    for tip in (None, 'bad', '2026-12-01T00:00:00'):
        assert not postponed_void(now, tip, False)
