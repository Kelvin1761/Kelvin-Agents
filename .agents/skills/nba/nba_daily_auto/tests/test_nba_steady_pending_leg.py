import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nba_steady_policy as p  # noqa: E402


def _rec(leg_states, state="lost"):
    return {"strategy_profile": p.C_POLICY, "state": state, "odds": 2.2, "profit": -1, "day": "2026-12-01",
            "legs": [{"state": s} for s in leg_states]}


def test_lost_slip_with_pending_leg_not_counted_until_final():
    assert p.counted([_rec(["lost", "pending"])], policy=p.C_POLICY) == []
    assert len(p.counted([_rec(["lost", "won"])], policy=p.C_POLICY)) == 1


def test_invalid_status_type_pauses_instead_of_raising(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    path.write_text('{"status": []}')
    monkeypatch.setenv("WONGCHOI_NBA_STEADY_STATE_C", str(path))
    monkeypatch.setattr(p, "state_path", lambda policy=p.POLICY: path)
    assert p.load_state(p.C_POLICY)["status"] == "paused"
