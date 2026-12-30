import copy
import io
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge
import pack
import replay
from hkjc_racing_engine.engine_core import RacingEngine


def leaf(venue, debut=False, surface=True):
    horse = dict(is_debut=debut, barrier=3, last_6_finishes="5-6-2", _data={"position_pi": "上升軌"})
    if surface:
        horse["_data"]["surface_performance_shadow"] = "今場=跑馬地草地 80.0分 | 跑馬地草地 80.0分(有效樣本4.0/原始4)"
    e = RacingEngine(horse, dict(venue=venue, distance="1200", race_date="2021-10-20"))
    value = e._race_shape_context_score({"draw_score": 60})[0]
    return value, e.race_shape_detail["live_profile"]


@pytest.mark.parametrize("surface", [True, False])
def test_true_legacy_and_restore(surface, monkeypatch):
    monkeypatch.setenv("WC_HKJC_HV_RACE_SHAPE_PROFILE", "legacy_v2")
    on = leaf("跑馬地", surface=surface)
    assert on[1] == "v3_surface"
    assert on[0] == (69 if surface else 60)
    controls = [leaf("沙田"), leaf("沙田AWT"), leaf("跑馬地", debut=True)]
    with replay.legacy_arm():
        old = leaf("跑馬地", surface=surface)
        assert old[1] == "legacy_v2" and old[0] != on[0] and old[0] != 60
        assert [leaf("沙田"), leaf("沙田AWT"), leaf("跑馬地", debut=True)] == controls
    assert leaf("跑馬地", surface=surface) == on


def race(day="2023-02-01", venue="HappyValley"):
    return dict(
        date=day,
        meeting=f"{day}_{venue}",
        race=1,
        venue=judge.canonical_venue(venue),
        engine="abc",
        pit=replay.PRIORS_SHA,
        prior_rows=3,
        surface_observed=int(venue == "HappyValley"),
        horses=[dict(n=2, pos=None, trial=1.5, v3=60, legacy=65), dict(n=1, pos=1, trial=0.0, v3=64, legacy=62)],
    )


FIELD = {1: (1, 0.7), 2: (None, 0.3)}


def outputs():
    return {(b, p): io.StringIO() for b in ("blend", "engine") for p in ("v3", "legacy")}


def test_paired_blend_is_live_formula_on_whole_field():
    r = race()
    before = copy.deepcopy(r)
    params = judge.model_blend.frozen()
    result = judge.pair(r, FIELD, params)
    for prof in ("v3", "legacy"):
        hs = r["horses"]
        pre = {h["n"]: h[prof] - h["trial"] for h in hs}
        d = judge.model_blend.deltas(pre, {k: v[1] for k, v in FIELD.items()}, params)
        expected = [round(h[prof] + round(d[h["n"]], 4), 4) for h in hs]
        assert [h["raw"] for h in result["blend", prof]["horses"]] == expected
        assert [h["raw"] for h in result["engine", prof]["horses"]] == [h[prof] for h in hs]
    assert before == r and result == judge.pair(r, FIELD, params)


@pytest.mark.parametrize("day", [replay.START, "2021-07-14"])
def test_calibration_season_accepts_missing_probability(day):
    result = judge.pair(race(day), {1: (1, None), 2: (None, None)}, judge.model_blend.frozen())
    assert result["blend", "v3"] == result["engine", "v3"]


@pytest.mark.parametrize(
    "date,valid",
    [(replay.END, True), ("2020-08-31", False), ("2024-08-01", False), ("2024-02-30", False), ("2024-7-1", False)],
)
def test_dev_boundaries(date, valid):
    if valid:
        assert replay.dev(date) == date
    else:
        with pytest.raises(ValueError):
            replay.dev(date)


@pytest.mark.parametrize(
    "kind",
    [
        "missing_runner",
        "duplicate",
        "wrong_date",
        "wrong_venue",
        "placing",
        "missing_p",
        "invalid_p",
        "nan",
        "infinity",
    ],
)
def test_pair_rejects_bad_evidence(kind):
    r, field = race(), dict(FIELD)
    if kind == "missing_runner":
        r["horses"].pop()
    if kind == "duplicate":
        r["horses"].append(r["horses"][0])
    if kind == "wrong_date":
        r["date"] = "2023-02-02"
    if kind == "wrong_venue":
        r["venue"] = "沙田"
    if kind == "placing":
        field[1] = (2, 0.7)
    if kind in ("missing_p", "invalid_p"):
        field[1] = (1, None if kind == "missing_p" else 1.1)
    if kind == "nan":
        r["horses"][0]["v3"] = float("nan")
    if kind == "infinity":
        r["horses"][0]["trial"] = float("inf")
    with pytest.raises(ValueError):
        judge.pair(r, field, judge.model_blend.frozen())


@pytest.mark.parametrize(
    "kind", ["ok", "st_change", "noop", "duplicate_race", "missing_race", "wrong_pit", "wrong_engine", "wrong_count"]
)
def test_cannot_judge_partial_or_unwired_dump(kind):
    hv, st = race(), race("2024-02-01", "ShaTin")
    ref = {(r["meeting"], r["race"]): FIELD for r in [hv, st]}
    rows = [hv, st]
    if kind != "st_change":
        for h in st["horses"]:
            h["legacy"] = h["v3"]
    if kind == "noop":
        for h in hv["horses"]:
            h["legacy"] = h["v3"]
    if kind == "duplicate_race":
        rows.append(hv)
    if kind == "missing_race":
        rows.pop()
    if kind == "wrong_pit":
        hv["pit"] = "other"
    if kind == "wrong_engine":
        hv["engine"] = None
    if kind == "wrong_count":
        hv["prior_rows"] += 1
    streams = outputs()
    args = ([json.dumps(r) for r in rows], ref, {st["date"]: 3, hv["date"]: 3}, "abc", streams)
    if kind == "ok":
        assert judge.prepare(*args) == {"blend": 2, "engine": 2}
        assert all(len(s.getvalue().splitlines()) == 2 for s in streams.values())
    else:
        with pytest.raises(ValueError):
            judge.prepare(*args)


def test_market_uses_only_supplied_prices_and_drops_tied_keys(tmp_path, monkeypatch):
    mr = judge.market_ruler
    monkeypatch.setattr(mr, "hkjc_odds", lambda: pytest.fail("unexpected live result lookup"))
    frame = pd.DataFrame(
        [("2023-02-01", "跑馬地", 1, 1, 3.0), ("2023-02-01", "跑馬地", 1, 2, 6.0), ("2023-02-01", "跑馬地", 1, 2, 7.0)],
        columns=["Date", "Venue", "RaceNo", "Rank", "Odds"],
    )
    prices = mr.index_hkjc_odds(frame)
    assert len(prices) == 1
    path = tmp_path / "base.jsonl"
    a = judge.pair(race(), FIELD, judge.model_blend.frozen())["engine", "v3"]
    path.write_text(json.dumps(a))
    assert mr.load_hkjc(path, odds=prices)[0]["rows"][0]["sp"] == 3
    assert mr.load_hkjc(path, odds={})[0]["rows"][0]["sp"] is None


@pytest.mark.parametrize(
    "rank,gap,b,lo,guards,expected",
    [
        ("PASS", 0, "FAIL", -0.1, True, (True, False)),
        ("PASS", 0.01, "FAIL", -0.1, True, (False, False)),
        ("REJECT", 0.01, "PASS", 0, True, (False, True)),
        ("REJECT", -0.01, "PASS", 0.001, True, (False, False)),
        ("REJECT", -0.01, "PASS", -0.1, False, (False, False)),
    ],
)
def test_m3_routes(rank, gap, b, lo, guards, expected):
    ranking = dict(verdict=rank, dlogloss=[0, lo, 0.1], guardrails={"passed": guards})
    market = dict(mismatched_races=0, fit_failures=[], paired=dict(verdict=b, gap_change={"dll_per_race": gap}))
    assert tuple(judge.routes(ranking, market).values()) == expected
    market["paired"]["gap_change"]["dll_per_race"] = None
    with pytest.raises(ValueError):
        judge.routes(ranking, market)


def test_pack_refuses_unsealed_source_before_creating_job(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("Date\n2024-08-01")
    with pytest.raises(ValueError, match="digest"):
        pack.make(tmp_path, p, p, tmp_path / "out")
    assert not (tmp_path / "out/job.json").exists()


def test_smoke_without_warmup_result_files_fails(tmp_path):
    root = tmp_path / "_research_old_season_results"
    root.mkdir()
    dates = ["2019-09-01", "2020-09-06"]
    for day in dates:
        (root / f"{day}.json").write_text("{}")
    replay.require_history(tmp_path, dates)
    (root / "2019-09-01.json").unlink()
    with pytest.raises(ValueError, match="1 missing"):
        replay.require_history(tmp_path, dates)


def test_local_judge_runs_both_real_rulers(tmp_path, monkeypatch):
    import hashlib
    import numpy as np

    rng = np.random.default_rng(499)
    rows, reference, market = [], {}, []
    # Include warmup as for the real archive. No production data or cloud model.
    market.append(dict(Date="2019-09-01", Venue="跑馬地", RaceNo=1, Rank=1, Odds=3))
    for year in (2020, 2021, 2022, 2023):
        for i in range(1, 22):
            day = f"{year}-10-{i:02}"
            r = race(day, "HappyValley" if i % 2 else "ShaTin")
            hs, field = [], {}
            for n, pos in enumerate(rng.permutation(8) + 1, 1):
                pos = int(pos)
                raw = float(65 - 0.4 * pos + rng.normal(0, 4))
                old = raw + float(rng.normal()) if i % 2 else raw
                hs.append(dict(n=n, pos=pos, trial=0.5 * (n == 1), v3=raw, legacy=old))
                field[n] = pos, float(rng.uniform(0.15, 0.85))
                market.append(dict(Date=day, Venue=r["venue"], RaceNo=1, Rank=pos, Odds=float(rng.uniform(2, 20))))
            r.update(horses=hs, prior_rows=len(market) - len(hs))
            rows.append(r)
            reference[r["meeting"], 1] = field
    source = tmp_path / "local.csv"
    pd.DataFrame(market).to_csv(source, index=False)
    monkeypatch.setattr(replay, "PIT_SHA", hashlib.sha256(source.read_bytes()).hexdigest())
    monkeypatch.setattr(judge, "read_reference", lambda directory: reference)
    monkeypatch.setattr(replay, "TRANSPORT_ENGINE", "abc")
    scores = tmp_path / "paired.jsonl"
    scores.write_text("".join(json.dumps(r) + "\n" for r in rows))
    report = judge.judge(scores, tmp_path, source)
    json.dumps(report, allow_nan=False)
    for b in ("blend", "engine"):
        assert report[b]["ranking"]["races"] == 63
        assert report[b]["market"]["common_races"] == 84
        assert report[b]["market"]["paired"]["gap_change"]["ci"]
        assert set(report[b]["routes"]) == {"catch_market", "beat_market"}


def test_job_publish_is_atomic_and_idempotent(tmp_path, monkeypatch):
    def mock_stage(source, pit, trials, stage):
        stage.mkdir()
        (stage / "replay.py").write_text("worker")
        (stage / "priors.csv").write_text("priors")
        (stage / "trials.json").write_text("trials")
        return {"input": [str(stage / "priors.csv"), str(stage / "trials.json")], "script": str(stage / "replay.py")}

    monkeypatch.setattr(pack, "stage_job", mock_stage)
    out = tmp_path / "job"
    pack.make(tmp_path, tmp_path, tmp_path, out)
    published = (out / "job.json").read_bytes()
    pack.make(tmp_path, tmp_path, tmp_path, out)
    assert (out / "job.json").read_bytes() == published
    (out / "priors.csv").write_text("other job")
    with pytest.raises(FileExistsError):
        pack.make(tmp_path, tmp_path, tmp_path, out)
    assert (out / "priors.csv").read_text() == "other job"


def test_smoke_seal_rejects_changed_scores_or_missing_races():
    import smoke

    r = race()
    s = dict(
        meeting=r["meeting"],
        race=r["race"],
        daily_prior_rows=r["prior_rows"],
        non_neutral_surface=r["surface_observed"],
        official_v3_sha256=smoke.fingerprint([(h["n"], h["v3"]) for h in r["horses"]]),
        legacy_sha256=smoke.fingerprint([(h["n"], h["pos"], h["legacy"], h["trial"]) for h in r["horses"]]),
    )
    smoke.check([r], [s])
    with pytest.raises(ValueError, match="missing"):
        smoke.check([], [s])
    r["horses"][1]["v3"] += 0.01
    with pytest.raises(ValueError, match="mismatch"):
        smoke.check([r], [s])


def test_precision_warning_only_blocks_a_positive_verdict():
    ranking = dict(verdict="PASS", dlogloss=[0, 0, 0.1], guardrails={"passed": True})
    market = dict(mismatched_races=0, paired=dict(verdict="FAIL", gap_change={"dll_per_race": -0.1}))
    market["fit_failures"] = ["Desired error not necessarily achieved due to precision loss."]
    assert judge.routes(ranking, market)["catch_market"]
    assert "待重擬" in judge.verdict(True, 1) and "值得再驗" not in judge.verdict(True, 1)
    assert "值得再驗" in judge.verdict(True, 0) and "REJECT" in judge.verdict(False, 3)
    for bad in (["Maximum number of iterations has been exceeded."], [*market["fit_failures"], "NaN result encountered."]):
        with pytest.raises(ValueError):
            judge.routes(ranking, market | {"fit_failures": bad})


def test_unverified_finishing_races_are_excluded_from_every_ruler():
    hv, wx, ok = race(), race("2021-10-20"), race("2021-11-03")
    wx.update(race=3)
    rows = (hv, wx, ok)
    ref = {(r["meeting"], r["race"]): FIELD for r in rows}
    out = outputs()
    moved = judge.prepare(map(json.dumps, rows), ref, {r["date"]: 3 for r in rows}, "abc", out)
    assert moved == {"engine": 4, "blend": 4}
    for o in out.values():
        assert [json.loads(v)["meeting"] for v in o.getvalue().splitlines()] == [hv["meeting"], ok["meeting"]]


def test_signal_only_in_excluded_race_does_not_count():
    keep, wx = race(), race("2021-10-20")
    wx.update(race=3)
    keep["surface_observed"] = 0
    for h in keep["horses"]:
        h.update(trial=0.0, legacy=h["v3"])
    ref = {(r["meeting"], r["race"]): FIELD for r in (keep, wx)}
    with pytest.raises(ValueError):
        judge.prepare([json.dumps(keep), json.dumps(wx)], ref, {r["date"]: 3 for r in (keep, wx)}, "abc", outputs())


def test_reported_top_four_must_match_replay_rows():
    import smoke

    r, params = race(), judge.model_blend.frozen()
    ref = {(r["meeting"], 1): FIELD}
    sample = dict(meeting=r["meeting"], race=1, **smoke.summary(r, FIELD, params))
    smoke.check_summaries([r], [sample], ref, params)
    sample["blend"]["v3_top4"] = sample["blend"]["v3_top4"][::-1]
    with pytest.raises(ValueError, match="summary"):
        smoke.check_summaries([r], [sample], ref, params)


def test_missing_trial_scores_stop_the_judge():
    r = race()
    for h in r["horses"]:
        h["trial"] = 0.0
    with pytest.raises(ValueError, match="trial"):
        judge.prepare([json.dumps(r)], {(r["meeting"], 1): FIELD}, {r["date"]: 3}, "abc", outputs())


def test_trial_table_must_be_the_registered_file(tmp_path):
    (tmp_path / "t.json").write_text('{"trials": {}}')
    with pytest.raises(ValueError, match="unverified"):
        replay.install_trials(tmp_path / "t.json")
