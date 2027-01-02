"""I628／EXP-20270102-21：近績穩定性兩個研究開關（預設關＝舊行為逐位不變）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from au_racing_engine.engine_core import RacingEngine  # noqa: E402

CTX = {"race_class": "BM70, Handicap", "distance": "1400m", "field_summary": {"count": 10},
       "meeting_intelligence": {"venue": "Eagle Farm", "going": "Good 4"}}
DIRECT = "同場同程已有直接對位"


def engine(placings=None, **data):
    horse = {"horse_name": "T", "horse_number": "1", "barrier": 4, "weight": 57.0,
             "jockey": "A Rider", "trainer": "A Stable", "_data": dict(data)}
    eng = RacingEngine(horse, dict(CTX), facts_section="")
    if placings is not None:
        eng._official_entry_cache = [{"placing": p, "is_trial": False, "result_status": ""} for p in placings]
    return eng


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("WC_AU_RESEARCH_REPEAT_FIX", raising=False)
    monkeypatch.delenv("WC_AU_RESEARCH_MARGIN_FIX", raising=False)


# ── ① 同場同程直接對位 ──
REPEAT_CASES = [
    # (track_record_line, track_stats_line, 關, 開)
    ("同場: 3:0-0-0 | 同場同程: 1:0-0-0", "3:0-0-0", DIRECT, "同場樣本已有累積，但仍未形成穩定交代"),
    ("同場同程: 1:0-1-0", "", DIRECT, DIRECT),
    ("同場同程: 1:1-0-0-0", "", DIRECT, DIRECT),
    ("同場同程: 2:1-0-0", "", "", DIRECT),
    ("同場同程: 3:0-0-1", "3:2-1-0", "同場樣本已形成重覆前列交代", DIRECT),
    ("同場同程: 1:", "", DIRECT, ""),                 # 截斷：開咗行後面分支
    ("同場同程: 0:0-0-0", "", "", ""),
    ("同場同程: 2:0-0-0", "2:0-0-0", "同場樣本已有累積，但仍未形成穩定交代",
     "同場樣本已有累積，但仍未形成穩定交代"),
]


@pytest.mark.parametrize("line,stats,off,on", REPEAT_CASES)
def test_repeat_fix(monkeypatch, line, stats, off, on):
    assert engine(track_record_line=line, track_stats_line=stats)._repeatability_brief() == off
    monkeypatch.setenv("WC_AU_RESEARCH_REPEAT_FIX", "0")
    assert engine(track_record_line=line, track_stats_line=stats)._repeatability_brief() == off
    monkeypatch.setenv("WC_AU_RESEARCH_REPEAT_FIX", "1")
    assert engine(track_record_line=line, track_stats_line=stats)._repeatability_brief() == on


# ── ② 輸距趨勢頭馬當 0.0 ──
def _trend(placings):
    eng = engine(placings)
    score = eng._consistency_score()[0]
    factors = [a["factor"] for a in eng.consistency_detail["adjustments"] if a["factor"].startswith("輸距趨勢")]
    return score, factors


MARGIN_CASES = [
    (["1/10", "1/8", "5/10 (-4.0L)", "6/10 (-5.0L)"], [], ["輸距趨勢改善"]),
    (["8/10 (-6.0L)", "9/10 (-5.0L)", "1/9", "1/12"], [], ["輸距趨勢惡化"]),
    (["10/12", "10/12", "5/10 (-4.0L)", "6/10 (-5.0L)"], [], []),           # 第十唔係頭馬
    (["3/10 (-1.0L)", "2/10 (-0.5L)", "1/9", "4/9 (-1.5L)"], [], []),       # 改變 < 2L
    (["2/10 (-6.0L)", "1/9 (+0.5L)", "7/9 (-8.0L)", "8/9 (-9.0L)"], ["輸距趨勢改善"], ["輸距趨勢改善"]),  # 有寫輸距照舊
    (["1", "1", "非標準賽果"], [], []),                                      # 得兩個數唔夠三個
]


@pytest.mark.parametrize("placings,off,on", MARGIN_CASES)
def test_margin_fix(monkeypatch, placings, off, on):
    base_score, factors = _trend(placings)
    assert factors == off
    monkeypatch.setenv("WC_AU_RESEARCH_MARGIN_FIX", "0")
    assert _trend(placings) == (base_score, off)
    monkeypatch.setenv("WC_AU_RESEARCH_MARGIN_FIX", "1")
    new_score, factors = _trend(placings)
    assert factors == on
    delta = {"輸距趨勢改善": 3.0, "輸距趨勢惡化": -3.0}
    assert new_score - base_score == pytest.approx(sum(delta[f] for f in on) - sum(delta[f] for f in off))


def test_flags_independent(monkeypatch):
    placings = ["1/10", "1/8", "5/10 (-4.0L)", "6/10 (-5.0L)"]
    monkeypatch.setenv("WC_AU_RESEARCH_REPEAT_FIX", "1")
    assert _trend(placings)[1] == []
    monkeypatch.delenv("WC_AU_RESEARCH_REPEAT_FIX")
    monkeypatch.setenv("WC_AU_RESEARCH_MARGIN_FIX", "1")
    assert engine(track_record_line="同場同程: 1:0-0-0")._repeatability_brief() == DIRECT
