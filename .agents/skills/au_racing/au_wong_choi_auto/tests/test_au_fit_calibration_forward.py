import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_fit_calibration_forward as f


def sample(tagged_position=5):
    return [{"date": f"2026-12-{day:02}", "tagged": tagged, "p_top3": 0.5,
             "p_win": 0.2, "position": tagged_position if tagged else 1}
            for day in range(9, 12) for tagged in (True, True, False)]


def test_cutoff_and_primary_verdict(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 2)
    monkeypatch.setattr(f, "TARGET_HORSES", 4)
    out = f.evaluate(sample(), draws=100)
    assert out["cutoff"] == "2026-12-10"
    assert out["tagged_horses"] == 4
    assert out["verdict"] == "supported"
    assert out["groups"]["control"]["top3"]["residual"] == 0.5
    assert f.evaluate(sample(1), draws=100)["verdict"] == "rejected"


def test_not_ready_or_missing_tag(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 4)
    assert f.evaluate(sample()) is None
    rows = sample()
    rows[0]["tagged"] = None
    with pytest.raises(ValueError):
        f.evaluate(rows)


def test_boundary_zero_is_undecided(monkeypatch):
    monkeypatch.setattr(f, "TARGET_DAYS", 2)
    monkeypatch.setattr(f, "TARGET_HORSES", 4)
    rows = sample(1)
    for row in rows:
        row["p_top3"] = 1.0
    assert f.evaluate(rows, draws=100)["verdict"] == "undecided"
