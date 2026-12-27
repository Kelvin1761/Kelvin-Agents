"""共用凍結判決核心：四態、舊格式、重算吻合、唔覆寫、唔拋錯。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frozen_specs as specs  # noqa: E402
import frozen_verdict as fv  # noqa: E402

SPEC = fv.Spec("demo-v1", (("n", "int"), ("ci", "ci"), ("verdict", "str"), ("model", "str")),
               lambda r: "PASS" if r["ci"][0] > 0 else "FAIL", minimum=(("n", 10),), model_field="model")
GOOD = {"n": 10, "ci": [0.1, 0.2], "verdict": "PASS", "model": "m1"}


def test_four_states(tmp_path):
    path = tmp_path / "x.json"
    assert fv.read(path, SPEC).state == fv.UNJUDGED
    path.write_text(json.dumps(GOOD))
    assert fv.read(path, SPEC, "m1").valid
    assert fv.read(path, SPEC, "m2").state == fv.OTHER_VERSION
    path.write_text(json.dumps({**GOOD, fv.STAMP: "demo-v0"}))
    assert fv.read(path, SPEC).state == fv.OTHER_VERSION
    path.write_text("{")
    assert fv.read(path, SPEC).state == fv.BROKEN


def test_legacy_missing_field_is_not_pass_and_file_untouched(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"verdict": "PASS"}))
    reading = fv.read(path, SPEC)
    assert reading.state == fv.BROKEN and reading.reason == fv.LEGACY and "舊格式，未能重驗" in reading.note()
    assert json.loads(path.read_text()) == {"verdict": "PASS"}
    stamped = fv.check({fv.STAMP: "demo-v1", "verdict": "PASS"}, SPEC)
    assert stamped.state == fv.BROKEN and stamped.reason.startswith("缺欄")


def test_pass_must_match_recompute_types_and_minimum():
    assert fv.check({**GOOD, "ci": [-0.1, 0.2]}, SPEC).reason.startswith("判決")
    assert not fv.check({**GOOD, "ci": [0.2, 0.1]}, SPEC).valid          # CI 倒轉
    assert not fv.check({**GOOD, "ci": [float("nan"), 0.1]}, SPEC).valid
    assert not fv.check({**GOOD, "n": True}, SPEC).valid                 # bool 唔當 int
    assert fv.check({**GOOD, "n": 9}, SPEC).reason.startswith("樣本唔夠")
    boom = fv.Spec("b", (), lambda r: 1 / 0)
    assert fv.check({}, boom).state == fv.BROKEN                         # 重算出錯都唔拋


def test_write_validates_and_never_overwrites(tmp_path):
    path = tmp_path / "x.json"
    assert fv.write(path, SPEC, {**GOOD, "verdict": "FAIL"}).state == fv.BROKEN and not path.exists()
    first = fv.write(path, SPEC, GOOD)
    assert first.valid and json.loads(path.read_text())[fv.STAMP] == "demo-v1"
    second = fv.write(path, SPEC, {**GOOD, "ci": [-0.2, -0.1], "verdict": "FAIL"})
    assert second.raced and not first.raced and second.result["verdict"] == "PASS" and not list(tmp_path.glob(".frozen-*"))


def test_registered_benter_spec_rejects_hollow_evidence():
    days = [f"2026-12-{d:02d}" for d in range(1, 31)] + [f"2027-01-{d:02d}" for d in range(1, 31)]
    base = {"verdict": "PASS", "lower_95": 0.001, "mean": 0.002, "days": days, "bootstrap": 2000,
            "seed": 20261216, "evidence": {d: [["k", "h"]] for d in days}}
    assert fv.check(base, specs.AU["bf_t10"]).valid
    assert not fv.check({**base, "evidence": {days[0]: []}}, specs.AU["bf_t10"]).valid
    assert not fv.check({**base, "evidence": {d: [] for d in days}}, specs.AU["sb_early"]).valid
    assert fv.check({"verdict": "PASS"}, specs.AU["sb_early"]).reason == fv.LEGACY
    assert not fv.check({**base, "lower_95": 5e-10}, specs.AU["bf_place_t10"]).valid   # 入位要 > 1e-9
