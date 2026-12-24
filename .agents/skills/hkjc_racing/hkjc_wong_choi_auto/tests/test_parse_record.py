"""變異測試（2026-12-24）：冇往績要係 None，唔可以變成一個數字畀下游當有證據。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine.scoring import parse_record  # noqa: E402


@pytest.mark.parametrize("value", [None, "", "冇紀錄", "(1-2-3)"])
def test_missing_record_is_none(value):
    assert parse_record(value) is None


def test_record_counts():
    assert parse_record("同程 (1-2-3-4)") == {"wins": 1, "seconds": 2, "thirds": 3, "starts": 10, "places": 6}
