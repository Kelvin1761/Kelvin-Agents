"""新模型混合（D11，試上線）：公式、場內零和、冇開唔變、任何唔啱成場退回。"""
import copy
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_auto_orchestrator as auto  # noqa: E402
from au_racing_engine import model_blend as mb  # noqa: E402
from au_racing_engine.renderer import (  # noqa: E402
    _display_tags, overlay_metadata, render_race_csv, render_race_markdown)
from au_racing_engine.scoring import compute_grade  # noqa: E402

MEETING = "2026-12-26 Randwick Race 1-8"
NOW = datetime(2026, 12, 26, 1, tzinfo=timezone.utc)
RAW = (66.0, 60.0, 55.0)


def logic():
    return {"race_analysis": {"race_number": 1}, "horses": {str(i): {
        "horse_number": str(i), "horse_name": f"H{i}", "jockey": f"J{i}", "trainer": f"T{i}", "barrier": i, "weight": 55 + i,
        "python_auto": {"ability_score": raw, "final_rank_score": raw, "rank_score": raw, "grade": compute_grade(raw),
                        "tags": {"good": [{"label": "舊", "scored": True}], "bad": [], "note": []},
                        "grade_transparency": {"summary": f"**綜合戰力分 = {raw:.2f} 分 → Grade = [X]**"}}}
        for i, raw in enumerate(RAW, 1)}}


def document(data, ps=(0.2, 0.5, 0.3)):
    return {"schema": 1, "date": MEETING[:10], "meeting": MEETING, "generated_at": "2026-12-26T00:30:00+00:00",
            "races": {"1": {"start_utc": "2026-12-26T02:00:00+00:00", "horses": {
                k: {"p": p, "engine_score": h["python_auto"]["ability_score"], "fingerprint": mb.fingerprint(h)}
                for (k, h), p in zip(data["horses"].items(), ps)}}}}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv(mb.ENV, "1")
    path = tmp_path / MEETING
    path.mkdir()
    return path


def run(folder, data, doc, *, reseal=True, now=NOW):
    if isinstance(doc, dict):
        if reseal:
            doc["seal"] = mb.seal(doc)
        doc = json.dumps(doc)
    if doc is not None:
        (folder / mb.FILE_NAME).write_text(doc)
    auto._apply_model_blend(data, folder / "Race_1_Logic.json", now)
    return data.get(mb.STATUS_KEY)


def test_formula_zero_sum_and_every_score_field(folder):
    data = logic()
    assert run(folder, data, document(data)) == {"applied": True, "reason": ""}
    a, b, w = 0.19080263285720847, 0.7259164263558285, 0.8502033329849582   # 凍結檔原數，改咗就要紅
    want = [10 * (a * r / 10 + b * math.log(p / (1 - p))) / w - r for r, p in zip(RAW, (0.2, 0.5, 0.3))]
    mean = sum(want) / 3
    for raw, w_i, h in zip(RAW, want, data["horses"].values()):
        pa = h["python_auto"]
        assert pa[mb.DELTA_KEY] == pytest.approx(w_i - mean, abs=1e-4)
        assert pa["ability_score"] == pa["final_rank_score"] == pa["rank_score"] == round(raw + pa[mb.DELTA_KEY], 4)
        assert round(pa["ability_score"] - pa[mb.DELTA_KEY], 4) == raw
        assert pa["grade"] == compute_grade(pa["ability_score"])
        assert f"綜合戰力分 = {pa['ability_score']:.2f} 分 → Grade = [{pa['grade']}]**" in pa["grade_transparency"]["summary"]
        assert mb.LABEL in pa["grade_transparency"]["summary"]
    assert sum(h["python_auto"][mb.DELTA_KEY] for h in data["horses"].values()) == pytest.approx(0, abs=3e-4)


def test_extreme_probability_is_clipped():
    out = mb.deltas({"1": 60.0, "2": 60.0}, {"1": 0.0, "2": 1.0}, mb.frozen())
    span = 2 * 10 * 0.7259164263558285 * math.log((1 - 1e-4) / 1e-4) / 0.8502033329849582
    assert out["2"] - out["1"] == pytest.approx(span)


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_off_changes_no_byte(folder, monkeypatch, value):
    data = logic()
    doc = document(data)
    before = copy.deepcopy(data)
    monkeypatch.delenv(mb.ENV) if value is None else monkeypatch.setenv(mb.ENV, value)
    assert run(folder, data, doc) is None
    assert json.dumps(data) == json.dumps(before)
    assert "model_blend" not in render_race_csv(copy.deepcopy(data)) + render_race_markdown(copy.deepcopy(data))
    assert "model_blend" not in json.dumps(overlay_metadata(data["horses"]))


def _set(field, value):
    return lambda d, s: d["horses"]["2"].__setitem__(field, value)


BAD = {
    "jockey": _set("jockey", "X"), "trainer": _set("trainer", "X"), "barrier": _set("barrier", 9),
    "weight": _set("weight", 50), "missing_weight": _set("weight", None), "renamed": _set("horse_name", "Z"),
    "scratched": _set("scratched", True),
    "engine_changed": lambda d, s: d["horses"]["2"]["python_auto"].update(ability_score=60.01),
    "engine_missing": lambda d, s: d["horses"]["2"]["python_auto"].pop("ability_score"),
    "withdrawn": lambda d, s: d["horses"].pop("3"),
    "roster_short": lambda d, s: s["races"]["1"]["horses"].pop("3"),
    "wrong_day": lambda d, s: s.update(date="2026-12-25"),
    "wrong_meeting": lambda d, s: s.update(meeting="2026-12-26 Flemington Race 1-8"),
    "wrong_schema": lambda d, s: s.update(schema=2),
    "no_race": lambda d, s: s["races"].clear(),
    "races_list": lambda d, s: s.update(races=[]),
    "made_after_start": lambda d, s: s.update(generated_at="2026-12-26T03:00:00+00:00"),
    "made_in_future": lambda d, s: s.update(generated_at="2026-12-26T01:30:00+00:00"),
    "naive_time": lambda d, s: s.update(generated_at="2026-12-26T00:30:00"),
    "null_p": lambda d, s: s["races"]["1"]["horses"]["1"].update(p=None),
    "p_above_one": lambda d, s: s["races"]["1"]["horses"]["1"].update(p=1.2),
}


@pytest.mark.parametrize("name", BAD)
def test_any_problem_drops_whole_race(folder, name):
    data = logic()
    doc = document(data)
    BAD[name](data, doc)
    before = copy.deepcopy(data["horses"])
    status = run(folder, data, doc)
    assert status["applied"] is False and status["reason"]
    assert data["horses"] == before


@pytest.mark.parametrize("broken", [None, "{", "[]", "null"])
def test_broken_file(folder, broken):
    data = logic()
    before = copy.deepcopy(data["horses"])
    assert run(folder, data, broken)["applied"] is False
    assert data["horses"] == before


def test_edited_probability_breaks_seal_and_race_already_started(folder):
    data = logic()
    doc = document(data)
    doc["seal"] = mb.seal(doc)
    doc["races"]["1"]["horses"]["1"]["p"] = 0.9
    assert run(folder, data, doc, reseal=False)["reason"] == "新模型預測檔內容唔完整"
    late = datetime(2026, 12, 26, 2, tzinfo=timezone.utc)
    assert run(folder, data, document(data), now=late)["applied"] is False


def test_label_reaches_chip_overlay_and_csv(folder):
    data = logic()
    run(folder, data, document(data))
    csv_text, report = render_race_csv(data), render_race_markdown(data)
    assert csv_text.splitlines()[0].endswith("model_blend_delta,model_blend_p")
    assert mb.LABEL in report and "試上線" in report
    for key, h in data["horses"].items():
        pa = h["python_auto"]
        chips = [t for tone in _display_tags(pa).values() for t in tone if t["label"].startswith("新模型")]
        assert len(chips) == 1 and chips[0]["impact"] == pa[mb.DELTA_KEY] and mb.LABEL in chips[0]["why"]
        item = overlay_metadata(data["horses"])["horses"][key]["overlays"][-1]
        assert (item["label"], item["value"]) == (mb.LABEL, pa[mb.DELTA_KEY])
        assert pa["tags"]["good"] == [{"label": "舊", "scored": True}]
    assert re.search(r"新模型 [+-]\d", report)


def test_full_scorer_passes_validation_and_off_is_identical(folder, monkeypatch):
    """真評分主路徑（連 validate_logic_data）：開咗過到總分核對；關咗同未接駁之前一樣。"""
    sys.path.insert(0, str(Path(__file__).parent))
    from test_market_reference import _logic
    path = folder / "Race_1_Logic.json"

    def score():
        data = _logic(with_odds=False)
        for i, h in enumerate(data["horses"].values(), 1):
            h.setdefault("weight", 55)
            h["barrier"] = str(i)
        path.write_text(json.dumps(data, ensure_ascii=False))
        return auto.score_logic_data(path, logic_data=data)

    monkeypatch.delenv(mb.ENV)
    off = score()
    n = len(off["horses"])
    doc = document(off, [2 * i / (n * (n + 1)) for i in range(1, n + 1)])
    doc["races"]["1"]["start_utc"] = "2099-01-01T00:00:00+00:00"
    doc["generated_at"] = "2026-01-01T00:00:00+00:00"
    doc["seal"] = mb.seal(doc)
    (folder / mb.FILE_NAME).write_text(json.dumps(doc))
    assert json.dumps(score(), sort_keys=True, default=str) == json.dumps(off, sort_keys=True, default=str)
    monkeypatch.setenv(mb.ENV, "1")
    on = score()
    assert on[mb.STATUS_KEY] == {"applied": True, "reason": ""}
    for key, h in on["horses"].items():
        pa = h["python_auto"]
        assert round(pa["ability_score"] - pa[mb.DELTA_KEY], 4) == off["horses"][key]["python_auto"]["ability_score"]
    ranked = sorted(on["horses"].values(), key=lambda h: h["python_auto"]["rank"])
    scores = [h["python_auto"]["ability_score"] for h in ranked]
    assert scores == sorted(scores, reverse=True)
