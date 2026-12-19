import importlib.util
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "scripts/exotics_dev_diagnostic.py"
spec = importlib.util.spec_from_file_location("exotics_dev_diagnostic", p)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_ticket_counts_and_multiple_qp_hits():
    result = m.tickets([1, 2, 3, 4, 5], [1, 2, 3])
    assert result == {"q": (1, 1, 10, 4), "qp": (3, 2, 10, 4), "trifecta": (1, 1, 60, 12)}


def test_banker_misses_when_winner_not_first_pick():
    result = m.tickets([1, 2, 3, 4, 5], [2, 3, 4])
    assert result["q"][:2] == (1, 0)
    assert result["qp"][:2] == (3, 0)
    assert result["trifecta"][:2] == (1, 0)


def test_order_and_outside_top_five():
    result = m.tickets([1, 2, 3, 4, 5], [1, 2, 6])
    assert result["qp"][:2] == (1, 1)
    assert result["trifecta"][:2] == (0, 0)


def test_future_power_is_reproducible_and_sized():
    result = m.power()
    assert result["scenarios"][0]["difference_pp"] == 0
    assert 0.03 < result["scenarios"][0]["rejection_rate"] < 0.08
    assert result["scenarios"][1]["rejection_rate"] < result["scenarios"][2]["rejection_rate"]
