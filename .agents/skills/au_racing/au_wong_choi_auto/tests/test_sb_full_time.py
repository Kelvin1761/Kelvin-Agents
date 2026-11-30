"""EXP-20261127-02：S2 leaf 混合、回退開關、冇表唔混合。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from au_racing_engine import sb_full_time as S2  # noqa: E402


def test_blend_is_half_pace_figure_half_speed(monkeypatch):
    monkeypatch.delenv("WC_AU_S2_LIVE", raising=False)
    new, d = S2.blend(70.0, {"sb_full_time": {"z": 1.0, "status": "ok"}})
    assert new == pytest.approx(0.5 * 70 + 0.5 * 70) and d["original"] == 70.0
    new, _ = S2.blend(70.0, {"sb_full_time": {"z": 0.0, "status": "no_history"}})
    assert new == pytest.approx(65.0)          # 冇全程速度 = 60，照混（同研究一樣）


def test_no_prepare_or_switch_off_keeps_original(monkeypatch):
    monkeypatch.delenv("WC_AU_S2_LIVE", raising=False)
    assert S2.blend(70.0, {}) == (70.0, None)
    monkeypatch.setenv("WC_AU_S2_LIVE", "0")
    assert S2.blend(70.0, {"sb_full_time": {"z": 1.0}}) == (70.0, None)


def test_prepare_without_table_blends_neutral_and_clears_stale(tmp_path, monkeypatch):
    monkeypatch.delenv("WC_AU_S2_LIVE", raising=False)
    logic = {"horses": {"1": {"horse_name": "A"}}}
    logic["horses"]["1"]["sb_full_time"] = {"z": 2.5, "status": "ok"}      # 上次評分留低嘅舊值
    assert S2.prepare_field(logic, tmp_path, 1, "2026-11-28", "1200m", "Good 4", events_path=tmp_path / "nope.gz") is False
    # 冇表：舊 z 清走、全場 z 0 照混（唔可以淨乘權重）
    assert logic["horses"]["1"]["sb_full_time"] == {"raw": None, "z": 0.0, "status": "no_table"}
    assert S2.blend(70.0, logic["horses"]["1"])[0] == 65.0


def test_weight_multiplier_matches_dimension():
    from au_racing_engine.dimensions import _S2_MULT
    assert _S2_MULT == S2.WEIGHT_MULT == pytest.approx(0.177 / 0.108)


def test_late_conflict_does_not_erase_prior_event(tmp_path, monkeypatch):
    monkeypatch.setattr(S2, "_run_context", lambda line: {"winning_time": float(line.split("TIME:")[1])})
    first, later = tmp_path / "first", tmp_path / "later"
    first.mkdir(); later.mkdir()
    for folder, seconds in ((first, 70), (later, 71)):
        (folder / "A Race 1 Formguide.md").write_text(
            f"[1] Horse (1)\nTrack R1 2026-01-01 1200m cond:Good4 margin:0L TIME:{seconds}\n")
    events, _ = S2.build_events([("2026-02-01", first), ("2026-04-01", later)])
    prior = [e for e in events if e["first_seen"] < "2026-03-01" and
             (not e.get("conflict_seen") or e["conflict_seen"] >= "2026-03-01")]
    assert len(prior) == 1 and prior[0]["total"] == 70
    assert not [e for e in events if e["first_seen"] < "2026-05-01" and
                (not e.get("conflict_seen") or e["conflict_seen"] >= "2026-05-01")]


def test_lookup_filters_conflicts_and_rows_as_of(monkeypatch):
    event = {"date": "2026-01-01", "first_seen": "2026-02-01", "conflict_seen": "2026-04-01",
             "rows": [{"first_seen": "2026-02-01"}, {"first_seen": "2026-03-01"}]}
    monkeypatch.setattr(S2, "_read_events", lambda *_: (event,))
    monkeypatch.setattr(S2.fts, "context_lookup", lambda events, date: (events, len(events)))
    S2._lookup.cache_clear()
    assert len(S2._lookup("x", 1, "2026-03-01")[0]["rows"]) == 1
    assert S2._lookup("x", 1, "2026-04-02") is None
    S2._lookup.cache_clear()
