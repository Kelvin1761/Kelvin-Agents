import datetime as dt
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
        d = days[i * len(days) // n]
        out.append(dict(date=d, book_day=d, y=float(g.random() < run.sig(0.9 * a + signal * x)), a=a, m=a, x=x, n=3,
                        tour=("ATP", "WTA")[i % 2], event=f"e{i // 60}"))
    return out


def good():
    o = {f"混合−{q}|{g}": (-.01, -.02, -.005) for q in ("A縮放", "A") for g in ("開始日", "賽會")}
    return dict(o, **{"混合−A|ATP": (-.02, -.03, -.01), "混合−A|WTA": (-.01, -.02, .001)})


def test_real_signal_passes_and_noise_does_not():
    assert confirm.verdict(confirm.evaluate(synth(0.6), "2024", run)) == "過關"
    assert confirm.verdict(confirm.evaluate(synth(0.0), "2024", run)).startswith("唔過")


def test_late_finished_training_match_cannot_leak(monkeypatch):
    """開始日夠早但實際 7 月 2 日先打嘅場，反轉賽果唔准郁到 7 月擬合。"""
    rows = [r for r in synth(0.6) if r["date"] < "2024-07-08"]
    late = [r for r in rows if r["date"] == "2024-06-15"][:40]
    for r in late:
        r["book_day"] = "2024-07-02"
    fits = []
    real = run.fit
    monkeypatch.setattr(run, "fit", lambda X, y: fits.append(real(X, y)) or fits[-1])
    confirm.evaluate(rows, "2024", run)
    first = [f.copy() for f in fits]
    fits.clear()
    for r in late:
        r["y"] = 1 - r["y"]
    confirm.evaluate(rows, "2024", run)
    assert all(np.array_equal(p, q) for p, q in zip(first, fits))


def test_verdict_rules():
    assert confirm.verdict(good()) == "過關"
    assert confirm.verdict(dict(good(), **{"混合−A|WTA": (.01, .002, .02)})).startswith("唔過")
    with pytest.raises(SystemExit):
        confirm.verdict(dict(good(), **{"混合−A|WTA": (float("nan"),) * 3}))
    o = good()
    del o["混合−A|WTA"]
    with pytest.raises(SystemExit):
        confirm.verdict(o)


def test_nan_input_and_short_training_stop():
    rows = synth(0.6)
    rows[-1]["a"] = float("nan")
    with pytest.raises(SystemExit):
        confirm.evaluate(rows, "2024", run)
    with pytest.raises(SystemExit):
        confirm.evaluate(synth(0.6, 200), "2024", run)


def test_two_wangs_stay_apart():
    import sources
    got = []
    for a in ("Wang Xin.", "Wang Xiy."):
        raw = dict(Winner=a, Loser="Mcnally C.")
        keys = tuple(sorted(sources.name_key(raw[c], True) for c in raw))
        got.append(confirm.full_names(sources, raw, keys))
    assert got[0] != got[1] and "mcnally c" in got[0]
    raw = dict(Winner="Wang Xiy.", Loser="Wang Xin.")          # 首字母撞名都分得開，次序跟 book_row（L 先過 W）
    keys = tuple(sorted(sources.name_key(raw[c], True) for c in raw))
    assert confirm.full_names(sources, raw, keys) == ("wang xin", "wang xiy")


def test_same_day_odds_not_used_and_sides_flip():
    r = run.Rating(.5)
    assert r.diff("ATP", "a", "b") == (0, 0)
    r.day([(None, "ATP", "a", "b", .7), (None, "ATP", "a", "c", .6)])
    d, n = r.diff("ATP", "a", "b")
    assert n == 1 and d > 0 and r.diff("ATP", "b", "a")[0] == -d


def test_clip_drops_outside_window(tmp_path):
    p = tmp_path / "w.csv"
    p.write_text("match_id,date\n1,2023-05-01\n2,2024-05-01\n3,2025-01-01\n")
    assert [r["match_id"] for r in confirm.clipped(p, ("match_id",), "2023-01-01", "2023-12-31")] == ["1"]


def test_only_matches_after_start_day_are_used():
    assert [confirm.clear_of_training("2024-05-22", d) for d in ("2024-05-21", "2024-05-22", "2024-05-23")] == [False, False, True]


def test_late_finish_voids_before_any_metric():
    confirm.no_late_finish([(1, "2024-05-26", "2024-06-09")])
    for day in ("2024-06-10", "2024-06-11"):
        with pytest.raises(SystemExit, match="資料無效"):
            confirm.no_late_finish([(1, "2024-05-26", "2024-06-09"), (2, "2024-05-26", day)])


def test_late_finish_counts_without_v2(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="資料無效"):
        fake(monkeypatch, tmp_path, False, late=15)


def test_conflict_limit_is_per_year():
    confirm.too_many_conflicts({"2023": 2600, "2024": 2600}, ["2024"] * 13)
    with pytest.raises(SystemExit):
        confirm.too_many_conflicts({"2023": 2600, "2024": 2600}, ["2024"] * 14)


def fake(monkeypatch, tmp_path, flip, late=1):
    """細型全流程：第 3 場冇 v2；flip＝書價話佢係另一邊贏。"""
    import sources
    from tennis_wc.model import market
    Id = sources.Identity
    names = (("aa", "a"), ("bb", "b"))
    full = ("aa a", "bb b")
    walk, mask, books, idents = [], [], [], {}
    for i in range(6):
        d = dt.date(2023, 5, 1 + i)
        start = d - dt.timedelta(late if i == 2 else 1)
        walk.append(f"{i},{start},1,0.5")
        mask.append(f"{i},{start},1,{int(i != 2)},1,2,ATP,clay")
        ident = Id("ATP", d, "clay", names, ("T", "L"), None)
        win = names[1] if flip and i == 2 else names[0]
        books.append((sources.BookRow(ident, True, frozenset(("PS",)), {k: (1.5, 2.6) for k in sources.BOOKS}, win, None), full))
        idents[i] = ident
    (tmp_path / "w").write_text("match_id,date,y,z_walk_forward\n" + "\n".join(walk))
    (tmp_path / "m").write_text("match_id,date,y,has_v2,subject_id,other_id,tour,surface\n" + "\n".join(mask))
    monkeypatch.setattr(confirm, "load_books", lambda *a: books)
    monkeypatch.setattr(sources, "open_ro", lambda *a: open(tmp_path / "w"))
    monkeypatch.setattr(sources, "identities", lambda *a: idents)
    monkeypatch.setattr(sources, "link", lambda *a: {i: i for i in range(6)})
    monkeypatch.setattr(confirm, "MAX_CONFLICT", 1)
    assert market
    args = type("A", (), dict(mode="dev2023", walk=tmp_path / "w", mask=tmp_path / "m", db="x", books="x"))
    return confirm.build(args)[0]


def test_conflict_without_v2_leaves_strength(monkeypatch, tmp_path):
    a = fake(monkeypatch, tmp_path, False)
    b = fake(monkeypatch, tmp_path, True)
    assert len(a) == len(b) == 5
    assert a[-1]["n"] == b[-1]["n"] + 1


def test_2024_needs_flag_and_opens_once(monkeypatch, tmp_path):
    base = ["c", "--mode", "final2024", "--walk", "x", "--mask", "x", "--db", "x", "--books", "x"]
    monkeypatch.setattr(sys, "argv", base)
    with pytest.raises(SystemExit, match="2024"):
        confirm.main()
    monkeypatch.setattr(sys, "argv", base + ["--go-2024", "--commit", ""])
    monkeypatch.setattr(confirm, "fingerprints", lambda a: {})
    monkeypatch.setattr(confirm, "HERE", tmp_path)
    monkeypatch.setattr(confirm, "MARKER", tmp_path / "s" / "OPENED.json")
    monkeypatch.setattr(confirm.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": ""})())
    monkeypatch.setattr(confirm, "build", lambda a: 1 / 0)
    (tmp_path / "seal.json").write_text("{}")
    with pytest.raises(ZeroDivisionError):
        confirm.main()
    assert "ZeroDivisionError" in (tmp_path / "s" / "OPENED.error.txt").read_text()
    with pytest.raises(FileExistsError):
        confirm.main()
