import importlib.util
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / "scripts/leader_gap.py"
spec = importlib.util.spec_from_file_location("leader_gap", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_gap_uses_summary_rounding_and_threshold():
    assert module.classify_gap(80, 77.04, "hkjc") == {"gap": 3.0, "category": "clear"}
    assert module.classify_gap(80, 77.06, "hkjc")["category"] == "close"
    assert module.classify_gap(80, 80, "HKJC")["category"] == "close"


def test_invalid_scores_and_unknown_platform():
    for a, b, platform in [(1, 2, "hkjc"), (float("nan"), 2, "hkjc"), (80, 70, "other")]:
        with pytest.raises(ValueError):
            module.classify_gap(a, b, platform)


def test_actual_place_rule():
    assert module.places(6) == 2
    assert module.places(7) == 3


def test_au_gap_is_independent_exploratory_threshold():
    assert module.classify_gap(80, 77, "au")["category"] == "clear"
    assert module.classify_gap(80, 77.1, "au")["category"] == "close"
