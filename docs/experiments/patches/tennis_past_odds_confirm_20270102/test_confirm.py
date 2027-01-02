import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import confirm  # noqa: E402

run = confirm.load_run()


def synth(signal, n=6000):
    g = np.random.default_rng(1)
    days = [f"{y}-{m:02d}-{d:02d}" for y in (2023, 2024) for m in range(1, 13) for d in (1, 8, 15, 22)]
    out = []
    for i in range(n):
        a, x = g.normal(0, 1, 2)
        y = float(g.random() < run.sig(0.9 * a + signal * x))
        out.append(dict(date=days[i * len(days) // n], y=y, a=a, m=a, x=x, n=3, tour=("ATP", "WTA")[i % 2],
                        event=f"e{i // 60}"))
    return out


def test_real_signal_passes_and_noise_does_not():
    assert confirm.verdict(confirm.evaluate(synth(0.6), "2024", run)) == "過關"
    assert confirm.verdict(confirm.evaluate(synth(0.0), "2024", run)).startswith("唔過")


def test_future_rows_do_not_change_earlier_months():
    rows = synth(0.6)
    early = [r for r in rows if r["date"] < "2024-03-01"]
    a, b = confirm.evaluate(early, "2024", run), confirm.evaluate(
        early + [dict(r, y=1 - r["y"]) for r in rows if r["date"] >= "2024-03-01"], "2024", run)
    assert a["n"] < b["n"]
    jan = [r for r in rows if r["date"] < "2024-02-01"]
    assert confirm.evaluate(jan, "2024", run)["n"] > 0


def test_one_tour_clearly_worse_blocks():
    o = {f"混合−{q}|{g}": (-.01, -.02, -.005) for q in ("A縮放", "A") for g in ("開始日", "賽會")}
    o.update({"混合−A|ATP": (-.02, -.03, -.01), "混合−A|WTA": (.01, .002, .02)})
    assert confirm.verdict(o).startswith("唔過")


def test_clip_drops_outside_window(tmp_path):
    p = tmp_path / "w.csv"
    p.write_text("match_id,date,y\n1,2023-05-01,1\n2,2024-05-01,0\n3,2025-01-01,1\n")
    assert [r["match_id"] for r in confirm.clipped(p, ("match_id",), "2023-01-01", "2023-12-31")] == ["1"]


def test_2024_needs_flag(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["c", "--mode", "final2024", "--walk", "x", "--mask", "x", "--db", "x", "--books", "x"])
    with pytest.raises(SystemExit, match="2024"):
        confirm.main()
