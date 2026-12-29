from copy import deepcopy
from datetime import date, timedelta
import gzip
import json

import numpy as np
import pytest

import sectionals as s
import judge as j


def card(i):
    day = date(2026, 8, 5) + timedelta(days=i)
    rows = []
    for n in range(1, 7 + i % 2):
        f = {arm: {k: float((n + i) % 3) for k in s.feature_names(arm)} for arm in s.ARMS}
        for label in s.COLS:
            f["B"]["missing_" + label] = 0
        rows.append(
            dict(
                n=n,
                name=str(n),
                pos=((n + i) % (6 + i % 2)) + 1,
                sp=2.0 + n,
                bsp=2.2 + n,
                engine=50.0 + n * 0.5 + (i + n) % 3,
                engine_off=50.0 + n * 0.5,
                d11=2.0 + n / 10,
                d11_off=2.0 + n / 9,
                A=f["A"],
                B=f["B"],
            )
        )
    return dict(date=str(day), meeting=str(day) + " Scone Race 1-1", race=1, venue="Scone", distance=1400, rows=rows)


def supported_fields():
    fields = [card(i) for i in range(45)]
    rng = np.random.default_rng(37)
    for r in fields:
        field = r["rows"]
        latent = rng.normal(size=len(field))
        base = rng.normal(size=len(field))
        order = np.argsort(-(base + 0.8 * latent + rng.normal(size=len(field))))
        for pos, idx in enumerate(order, 1):
            row = field[idx]
            row.update(
                pos=pos,
                engine=float(50 + base[idx]),
                engine_off=float(49 + 0.8 * base[idx]),
                d11=float(2 + 0.5 * base[idx]),
                d11_off=float(2 + 0.4 * base[idx]),
            )
            for arm in s.ARMS:
                for k in row[arm]:
                    if not k.startswith("missing_"):
                        row[arm][k] = float(latent[idx])
    return fields


def ready(days=45):
    fields = supported_fields()[:days]
    for r in fields:
        for h in r["rows"]:
            for arm in s.ARMS:
                h[arm + "_older"] = {k: (None if v is None else 0.5 * v) for k, v in h[arm].items()}
    return j.dump(fields, "engine")


def test_no_data_bonus_constant_field_missing_markers_and_older():
    fields = ready(24)
    fields[-1]["rows"][0]["A"] = dict.fromkeys(s.feature_names("A"))
    data = j.walk(fields, "A")
    original = [h["ability"] for h in fields[-1]["rows"]]
    for k in ("main", "shuffle", "older"):
        predicted = [h["ability"] for h in data[k][-1]["rows"]]
        assert predicted[0] == original[0]
        assert sum(predicted) == pytest.approx(sum(original))
    assert not any(k.startswith("missing_") for k in j.model_columns("B"))
    assert np.all(j.score_shift(np.array([0.02, 0.02, np.nan]), 0.3, 0.8) == 0)
    assert np.all(j.score_shift(np.array([np.nan, 0.1, np.nan]), 0.3, 0.8) == 0)
    assert not np.allclose(original, [h["ability"] for h in data["main"][-1]["rows"]])


def test_only_past_dates_and_seeded_shuffle_repeat():
    fields = ready(24)
    first = j.walk(fields, "A")
    changed = deepcopy(fields)
    for h in changed[-1]["rows"]:
        h["pos"] = 8 - h["pos"]
        h["B"] = {}
    second = j.walk(list(reversed(changed)), "A")
    for k in first:
        assert [[h["ability"] for h in r["rows"]] for r in first[k]] == [
            [h["ability"] for h in r["rows"]] for r in second[k]
        ]
    assert all(h["ability"] == h["engine"] for r in first["main"][:20] for h in r["rows"])


def test_native_missing_stays_missing_and_flat_columns_are_excluded():
    z = np.array([[9.0, np.nan, 4.0], [np.nan, np.nan, 4.0], [7.0, 3.0, 4.0]])
    got = j.composite(z, np.array([7.0, 1.0, 4.0]), np.array([2.0, 1.0, 0.0]))
    assert got[0] == 1.0 and np.isnan(got[1]) and got[2] == 1.0


def test_real_rulers_placebos_strata_and_adjustment_on_simulation():
    fields = ready()
    report = j.compare(fields, "A")
    assert report["rank"]["races"] == 25
    assert set(report["placebos"]) == {"availability", "shuffle", "older"}
    assert report["markets"]["sp"]["common_races"] == 45
    assert report["markets"]["bsp"]["paired"]["gap_change"]["days"] == 25
    assert report["strata"]["six/complete"]["runners"] == sum(len(r["rows"]) for r in fields[20:])
    assert report["adjusted"] == report["rank"]


def test_power_both_gaps_empty_or_insufficient_and_holm():
    fields = ready(25)
    cov = j.coverage(fields, "A")
    assert cov["eligible_fraction"] == 1 and cov["missing"]["n"] == 0
    p = j.precheck(fields, cov["eligible_fraction"])
    assert set(p["trials"]) == {"1", "2"} and len(p["trials"]["1"]["runs"]) == 5
    assert p["meets_threshold"] == any(t["passes"] >= 3 for t in p["trials"].values())
    assert not j.precheck(fields, 0.0)["meets_threshold"]
    assert not j.precheck(fields[:20], 1.0)["meets_threshold"]
    assert j.holm({"A": 0.03, "B": 1.0})["A"]["p_holm"] == 0.06


def test_profitable_availability_placebo_is_paired_before_decision(monkeypatch):
    fields = ready(23)
    runs = j.walk(fields, "A")
    monkeypatch.setattr(j, "walk", lambda base, arm: runs)
    calls = []

    def verdict(base, cand, **kw):
        calls.append((base, cand))
        d = -0.001 if cand is runs["availability"] else -0.002
        if base is runs["availability"]:
            d = -0.001
        return dict(dlogloss=[d, d - 0.003, d + 0.003], verdict="REJECT")

    monkeypatch.setattr(j.ruler, "evaluate", verdict)
    monkeypatch.setattr(j.market_ruler, "evaluate", lambda *args, **kw: {})
    r = j.compare(fields, "A")
    assert calls[-1][0] is runs["availability"] and calls[-1][1] is runs["main"]
    assert r["adjusted"]["dlogloss"][0] > r["rank"]["dlogloss"][0]


def test_mixed_coverage_requires_two_horses_and_preserves_missing_scores():
    fields = ready(1)
    for h in fields[0]["rows"][1:]:
        h["A"] = dict.fromkeys(s.feature_names("A"))
    cov = j.coverage(fields, "A")
    assert cov["supported"]["n"] == 1 and cov["movable"] == 0
    assert cov["missing"]["n"] == len(fields[0]["rows"]) - 1


@pytest.mark.parametrize(
    "engine_open,d11_open,d11_days,delta,expected",
    [
        (True, False, 21, [0, 0, 0], "worth_confirmation"),
        (True, True, 21, [0, -0.002, 0.001], "worth_confirmation"),
        (True, True, 21, [-0.001, -0.003, 0.002], "worth_confirmation"),
        (True, True, 21, [0.001, -0.001, 0.003], "insufficient_support"),
        (True, True, 21, [-0.001, 0.001, 0.002], "insufficient_support"),
        (True, True, 21, [0, 0, None], "insufficient_support"),
        (True, True, 21, [0, 0, -0.001], "insufficient_support"),
        (True, False, 20, None, "insufficient_support"),
        (False, True, 21, None, "power_stop"),
    ],
)
def test_dev_entry_uses_engine_power_and_d11_safety(
    tmp_path, monkeypatch, engine_open, d11_open, d11_days, delta, expected
):
    fields = ready(21)
    for r in fields[d11_days:]:
        for h in r["rows"]:
            h["d11"] = None
    # B has zero coverage on both bases, so only A can enter the comparison.
    for r in fields:
        for h in r["rows"]:
            h["B"] = dict.fromkeys(s.feature_names("B"))
    monkeypatch.setattr(j, "OUT", tmp_path)
    (tmp_path / "dev-replay.json.gz").write_bytes(gzip.compress(b'{"counts": {}, "rows": []}'))
    monkeypatch.setattr(j.baselines, "fields", lambda _: (fields, {}))
    def bsp_for_dev(_):
        assert engine_open, "BSP opened before primary power gate"
        return {"matched": 0}

    monkeypatch.setattr(j.baselines, "bsp_for_dev", bsp_for_dev)

    def is_engine(races):
        h = races[0]["rows"][0]
        return h["ability"] == h["engine"]

    def power(races, fraction):
        passes = engine_open if is_engine(races) else d11_open
        return {"meets_threshold": bool(fraction and passes), "trials": {}}

    monkeypatch.setattr(j, "precheck", power)
    calls = []

    def compare(races, arm):
        pure = is_engine(races)
        calls.append(("engine" if pure else "d11", arm))
        # Market fit is required on the engine only.
        market = {"paired": {"gap_change": {"dll_per_race": 0 if pure else None}}, "fit_failures": []}
        return dict(
            rank={"verdict": "PASS" if pure else "REJECT"},
            adjusted={"dlogloss": [-0.003, -0.005, -0.001] if pure else delta, "p_dlogloss_ge0_boot": 0.001},
            markets={"sp": market},
        )

    monkeypatch.setattr(j, "compare", compare)
    expected_calls = [("engine", "A")] if engine_open else []
    if engine_open and d11_days > j.ruler.WARMUP_DAYS:
        expected_calls.append(("d11", "A"))
    for _ in range(2):
        calls.clear()
        j.main()
        report = json.loads((tmp_path / "results-v2.json").read_bytes())
        assert calls == expected_calls
        assert report["screens"] == {"A": expected, "B": "power_stop"}
        assert report["holm"] == (j.holm({"A": 0.001, "B": 1.0}) if engine_open else None)
