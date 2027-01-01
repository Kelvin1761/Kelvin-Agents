"""Controls use generated rows only; never fit the development population locally."""

import hashlib
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

import build
from design import ARMS, META, roster, validate_meta
from judge import analyse, decide, slope, verify
from power import design_power
from tennis_wc.model import ml_alone


def test_power_sees_information_and_empty_cells():
    ix = np.arange(160)
    frame = pd.DataFrame(
        dict(
            date=pd.date_range("2020-01-01", periods=160).strftime("%Y-%m-%d"),
            tour="ATP",
            tier=np.where(ix % 3, "ATP_500", "CHALLENGER"),
        )
    )
    mapping = {"ATP_500": "TOUR", "CHALLENGER": "LOW", "ITF": "LOW"}
    good = design_power(frame, mapping, effect=0.02, draws=100)
    assert good > 0.95 and design_power(frame, mapping, effect=0, draws=100) < 0.1
    assert good == design_power(frame, mapping, effect=0.02, draws=100)


def prediction_fixture():
    n = 640
    i = np.arange(n)
    y = (i % 2).astype(int)
    days = pd.date_range("2021-01-01", periods=40).strftime("%Y-%m-%d")
    return pd.DataFrame(
        dict(
            match_id=i + 1,
            date=days[i // 16],
            tour=np.where(i % 4 < 2, "ATP", "WTA"),
            tier="GRAND_SLAM",
            y=y,
            A=0.0,
            tour_split=(2 * y - 1) * 0.2,
            tier_split=-(2 * y - 1) * 0.3,
            joint=0.0,
        )
    )


def test_judge_all_rulings_and_major_group_veto():
    frame = prediction_fixture()
    mapping = {"GRAND_SLAM": "TOUR", "ITF": "LOW"}
    report = analyse(frame, mapping)
    calls, overall = decide(report)
    assert [calls[a]["verdict"] for a in ("tour_split", "tier_split", "joint")] == [
        "值得再驗",
        "REJECT（明顯變差）",
        "樣本分唔到",
    ]
    assert overall == "值得再驗" and report["tier_ITF"]["n"] == 0
    frame.loc[frame.tour == "WTA", "tour_split"] *= -0.1
    report = analyse(frame, mapping)
    assert report["all"]["tour_split"]["hi"] < 0
    assert "WTA" in decide(report)[0]["tour_split"]["harm"]


def seal_for(frame, mapping):
    return dict(
        mapping=mapping,
        cutoff="2026-11-30",
        roster=roster(frame),
        daily_A=pd.Series(np.logaddexp(0, frame.A) - frame.y * frame.A).groupby(frame.date).sum().to_dict(),
    )


def test_judge_rejects_unknown_level_prediction_from_specialist():
    frame = prediction_fixture().assign(tier="UNKNOWN")
    with pytest.raises(ValueError, match="UNKNOWN"):
        verify(frame, seal_for(frame, {"UNKNOWN": "UNKNOWN"}))


@pytest.mark.parametrize(
    "change",
    ["missing_row", "extra", "duplicate", "y", "date", "tour", "tier", "nonfinite", "arm", "baseline"],
)
def test_mismatches_do_not_become_verdicts(change):
    f = prediction_fixture()
    seal = seal_for(f, {"GRAND_SLAM": "TOUR", "ATP_500": "TOUR", "UNKNOWN": "UNKNOWN"})
    verify(f.sample(frac=1, random_state=11), seal)
    if change == "missing_row":
        f = f.iloc[1:]
    elif change in ("duplicate", "extra"):
        extra = f.iloc[[0]].copy()
        if change == "extra":
            extra["match_id"] = 1002
        f = pd.concat([f, extra])
    elif change == "arm":
        f = f.drop(columns="joint")
    else:
        col, value = {
            "y": ("y", 1),
            "date": ("date", "2026-12-01"),
            "tour": ("tour", ""),
            "tier": ("tier", "WTA_500"),
            "nonfinite": ("joint", np.nan),
            "baseline": ("A", 0.2),
        }[change]
        f.loc[0, col] = value
    with pytest.raises(ValueError):
        verify(f, seal)


def test_date_label_boundaries_and_conflict():
    f = prediction_fixture().iloc[:1].assign(tier="ATP_500", date="2026-11-30")
    mapping = {"ATP_500": "TOUR", "UNKNOWN": "UNKNOWN"}
    validate_meta(f, mapping, "2026-11-30")
    validate_meta(f.assign(tier="UNKNOWN"), mapping, "2026-11-30")
    for field, value in [
        ("y", None),
        ("tier", None),
        ("date", "2026-11-31"),
        ("date", "2026-12-01"),
        ("tour", "WTA"),
    ]:
        with pytest.raises(ValueError):
            validate_meta(f.assign(**{field: value}), mapping, "2026-11-30")


def test_calibration_has_intercept_and_reports_unidentifiable():
    # logit(P) = log(3) + log(3)*z at z=0 and z=1.
    z = np.repeat([0.0, 1.0], 40)
    y = np.r_[np.ones(30), np.zeros(10), np.ones(36), np.zeros(4)]
    assert slope(y, z) == pytest.approx(np.log(3), abs=1e-5)
    for z, y in [
        ([0.0, 1.0], [0, 1]),
        ([1.0, 1.0], [1, 0]),
        ([0.0, 1.0], [1, 1]),
        ([0.0, 1.0, 1.0], [0, 0, 1]),
    ]:
        assert slope(np.array(y), np.array(z)) is None


@pytest.mark.parametrize(
    "direction,expected", [(1, "值得再驗"), (-1, "REJECT（明顯變差）"), (0, "樣本分唔到")]
)
def test_last_line_for_all_three_family_decisions(tmp_path, direction, expected):
    from colab_followup import last_verdict

    f = prediction_fixture()
    for a in ARMS[1:]:
        f[a] = direction * (2 * f.y - 1) * 0.3
    seal = tmp_path / "seal.json"
    seal.write_text(json.dumps(seal_for(f, {"GRAND_SLAM": "TOUR", "ITF": "LOW"})))
    csv = tmp_path / "p.csv"
    f.to_csv(csv, index=False)
    _, program = build.programs({}, build.canonical_engine())
    script = tmp_path / "judge.py"
    script.write_text(program)
    out = subprocess.check_output([sys.executable, str(script), str(seal), str(csv)], text=True, timeout=30)
    assert last_verdict(out)[0] == "判決：" + expected


def smoke_input():
    model = ml_alone.manifest()
    rng = np.random.default_rng(1729)
    n = 1600
    dates = [
        "2023-01-01",
        "2023-01-08",
        "2023-01-14",
        "2023-01-15",
        "2023-01-28",
        "2023-01-29",
        "2023-02-05",
        "2023-02-12",
        "2023-02-19",
        "2023-02-26",
    ]
    i = np.arange(n)
    raw = pd.DataFrame(
        dict(
            match_id=i + 1,
            date=np.repeat(dates, n // len(dates)),
            tour=np.where(i % 3, "ATP", "WTA"),
            tier=np.choose(i % 3, ["UNKNOWN", "ATP_500", "CHALLENGER"]),
            surface=np.where(i % 5, "hard", "clay"),
        )
    )
    for c in model["columns"]:
        if c.startswith("z_"):
            raw[c] = rng.normal(size=n)
    raw["y"] = (
        raw.z_serve_first * np.where(raw.tour == "ATP", 1.0, -1.0) + rng.normal(size=n) * 0.4 > 0
    ).astype(int)
    raw.loc[::11, "z_serve_first"] = np.nan
    raw.loc[::17, "z_serve_edge"] = np.nan
    raw.loc[::19, "surface"] = ""
    return raw[[*META, "surface", *(c for c in model["columns"] if c.startswith("z_"))]]


def test_training_entrypoint_boundary_fallback_and_restart(tmp_path):
    from freeze import engine

    raw = smoke_input()
    old, _ = engine()
    s0 = raw.assign(z_rating_model=1.0, z_pressure_edge=np.nan, z_pressure_big=np.nan)
    setup = old["setup"](old["prepare"](s0))
    y, z, diff, names = old["alone_inputs"](s0, setup)
    tr, te = setup["folds"][0]
    assert set(raw.date[te]) == {"2023-01-28"}
    assert tr[raw.date == "2023-01-14"].all() and not tr[raw.date == "2023-01-15"].any()
    for i in (0, 11, 17, 19, 117):
        assert np.array_equal(z[i], ml_alone.features(raw.iloc[i], ml_alone.manifest()), equal_nan=True)

    shard = tmp_path / "tennis.00.csv"
    raw.to_csv(shard, index=False)
    test_rows = np.logical_or.reduce([t for _, t in setup["folds"]])
    spec = dict(
        fields=list(raw),
        columns=names,
        rounds=8,
        mapping=build.tier_mapping(),
        cutoff="2026-11-30",
        inputs={shard.name: build.digest(shard)},
        roster=roster(raw[test_rows]),
    )
    code, _ = build.programs(spec, build.canonical_engine())
    ns = {"__name__": "smoke"}
    exec(compile(code, "train.py", "exec"), ns)
    out = tmp_path / "out"
    runner_sha = hashlib.sha256(code.encode()).hexdigest()
    ns["run"](tmp_path, out, spec, runner_sha)
    path = out / "predictions.csv"
    pred = pd.read_csv(path, float_precision="round_trip").set_index("match_id")
    first = pred.loc[raw.match_id[te]]
    ref = old["odd"](old["booster"](y, z, diff, tr, 8), z[te], diff)
    np.testing.assert_allclose(first.A, ref, atol=1e-12, rtol=0)
    for arm in ARMS[1:]:
        assert np.max(abs(pred[arm] - pred.A)) > 1e-5
    unknown = pred.tier == "UNKNOWN"
    assert np.array_equal(pred.tier_split[unknown], pred.A[unknown])
    stats = json.loads((out / "metrics.json").read_text())
    assert sum(r["tier_split"] for r in stats["fallback"].values()) == unknown.sum()

    # Alter every ineligible outcome (including embargo and same-day labels).
    # All four predictions for this date must be bit-for-bit identical.
    y2 = y.copy()
    y2[~tr] = 1 - y2[~tr]
    scaled = ns["joint_inputs"](z, names)
    orig = ns["predict_fold"](
        y2, z, scaled, diff, raw.tour.to_numpy(), raw.tier.map(spec["mapping"]).to_numpy(), tr, te, 8
    )[0]
    for arm in ARMS:
        np.testing.assert_allclose(orig[arm], first[arm], rtol=0, atol=1e-12)
    weight = ns["training_weights"](np.array(["UNKNOWN", "LOW", "TOUR", "TOUR", "TOUR"]))
    assert weight[0] == 1 and weight.mean() == pytest.approx(1) and weight[1] > weight[2]
    np.testing.assert_equal(ns["joint_inputs"](old["mirror"](z, diff), names), old["mirror"](scaled, diff))

    checkpoint = sorted((out / "checkpoints").glob("*/*.json"))[-1]
    before = path.read_bytes()
    checkpoint.unlink()
    ns["run"](tmp_path, out, spec, runner_sha)
    assert path.read_bytes() == before
    ns["predict_fold"] = lambda *a: pytest.fail("retrained completed fold")
    ns["run"](tmp_path, out, spec, runner_sha)
    state = json.loads(checkpoint.read_text())
    state["body"]["predictions"]["A"][0] += 0.1
    checkpoint.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="checkpoint"):
        ns["run"](tmp_path, out, spec, runner_sha)
    with shard.open("a") as f:
        f.write("\n")
    with pytest.raises(ValueError, match="shard"):
        ns["run"](tmp_path, out, spec, runner_sha)


def test_pack_projects_only_raw_a_columns_without_rounding(tmp_path):
    src = tmp_path / "dev.csv"
    src.write_text(
        "match_id,date,tour,tier,y,z_serve_first,book_price\n"
        "23,2025-01-01,ATP,CHALLENGER,0,-.00000002345,2.2\n"
    )
    dest = tmp_path / "projected.csv"
    fields = [*META, "z_serve_first"]
    build.project(src, dest, fields)
    assert list(pd.read_csv(dest)) == fields
    assert "-.00000002345" in dest.read_text() and "2.2" not in dest.read_text()
    with pytest.raises(ValueError, match="column"):
        build.project(src, dest, [*fields, "z_serve_second"])


def test_holm_blocks_unadjusted_gain_and_all_four_blocks_matter():
    report = analyse(prediction_fixture(), {"GRAND_SLAM": "TOUR"})
    cell = report["all"]["tour_split"]
    cell["p"] = 0.02
    calls, _ = decide(report)
    assert calls["tour_split"]["p_holm"] == pytest.approx(0.06)
    assert calls["tour_split"]["verdict"] == "樣本分唔到"
    cell.update(p=0.001, parts=[-0.1, -0.1, 0.1, 0.1])
    assert decide(report)[0]["tour_split"]["verdict"] == "樣本分唔到"


def test_pack_tier_order_is_reproducible_across_processes():
    order = list(build.tier_mapping())
    assert order == sorted(order)
