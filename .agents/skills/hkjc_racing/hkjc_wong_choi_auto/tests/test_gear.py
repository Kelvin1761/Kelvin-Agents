import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import gear  # noqa: E402


def test_no_gear_marker_is_not_a_removal():
    assert gear.removed(["--", "-", " -- ", "", None]) == []
    assert gear.removed(["B-", "tt-", "CP1", "--"]) == ["B-", "tt-"]
    assert gear.removed(None) == []


def test_first_time_gear_unchanged():
    assert gear.first(["B1", "TT2", "--", "V"]) == ["B1"]
