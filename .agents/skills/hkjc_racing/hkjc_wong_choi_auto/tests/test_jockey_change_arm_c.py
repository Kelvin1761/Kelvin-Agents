"""EXP-20261201-21: arm C only removes an existing change penalty."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine._leaves import LeafScores


def test_arm_c_is_opt_in_and_only_removes_penalty(monkeypatch):
    rows = {False: {"win_rate": 10, "place_rate": 30},
            True: {"win_rate": 9, "place_rate": 27}}
    scorer = LeafScores()
    monkeypatch.delenv("WC_HKJC_JC_ARM", raising=False)
    assert scorer._jockey_change_adjustment(rows) == -1.5
    monkeypatch.setenv("WC_HKJC_JC_ARM", "C")
    assert scorer._jockey_change_adjustment(rows) == 0.0
    assert scorer._jockey_change_adjustment({}) == 0.0
    monkeypatch.setenv("WC_HKJC_JC_ARM", "A")
    assert scorer._jockey_change_adjustment(rows) == -1.5
