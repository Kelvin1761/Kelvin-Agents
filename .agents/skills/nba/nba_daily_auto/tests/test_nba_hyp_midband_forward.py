import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
spec = importlib.util.spec_from_file_location("midband_forward", ROOT / "docs/experiments/patches/nba_hyp_midband_forward/evaluate.py")
mid = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mid)


def test_snapshot_time_band_and_void(monkeypatch, tmp_path):
    def leg(p, timestamp, outcome=None):
        return {"key": ("2026-12-17",), "p_final": p, "y": 1,
                "outcome": outcome, "snapshot_created_at": timestamp}
    rows = [leg(.4, "2026-12-16T13:00:00Z"), leg(.599, "2026-12-16T13:00:00Z"),
            leg(.6, "2026-12-16T13:00:00Z"), leg(.5, "2026-12-16T12:59:59Z"),
            leg(.5, "2026-12-16T13:00:00Z", "void"), leg(.5, None)]
    monkeypatch.setattr(mid.ledger_api, "evaluate", lambda **kwargs: {"legs": rows})
    assert [r['p'] for r in mid.legs(tmp_path)] == [.4, .599]


def test_cutoff_waits_for_settlement_and_stays_at_first_day():
    rows = [{"d": f"2026-12-{day:02}", "p": .5, "y": 1} for day in range(17, 32) for _ in range(160)]
    rows += [{"d": f"2027-01-{day:02}", "p": .5, "y": 1} for day in range(1, 17) for _ in range(160)]
    rows[0]['y'] = None
    selected, ready = mid._cut(rows)
    assert len(selected) == 4800 and not ready
    rows[0]['y'] = 1
    selected, ready = mid._cut(rows)
    assert ready and selected[-1]['d'] == '2027-01-15'
