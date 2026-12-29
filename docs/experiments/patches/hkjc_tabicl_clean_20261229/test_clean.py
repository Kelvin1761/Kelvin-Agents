import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rebuild as r
from hkjc_history_replay_build import race_inputs
from hkjc_history_replay_pit import recover_profile_rows
from hkjc_pit_sections_build import clean_market_history
from hkjc_racing_engine.market_history import prev_log_odds
from hkjc_tabicl_features import past
from study import fold, judge

DAY = "2024-02-15"


def test_replay_and_training_same_day_withdrawal_and_nonfinish():
    result = dict(horse_no="1", horse_name="馬一(A001)", pos="UR", win_odds="12")
    card = {1: {"hkjc_horse_id": "HK_2019_A001"}, 2: {"hkjc_horse_id": "HK_2019_A002"}}
    official = dict(
        racedate=DAY,
        race_no=1,
        venue="跑馬地",
        results=[result, dict(horse_no="2", horse_name="馬二(A002)", pos="WXNR", win_odds="---")],
    )
    archive = dict(
        date=DAY, race=1, meeting=DAY + "_HappyValley", horses=[dict(n=1, pos=None), dict(n=2, pos=None)]
    )
    assert r.result_labels(official, card, archive) == {
        1: (99, True, "UR", 12.0),
        2: (99, False, "WXNR", None),
    }
    extra = dict(horse_no="", horse_name="後備(C001)", pos="WV", win_odds="---")
    official["results"].append(extra)
    assert len(r.result_labels(official, card, archive)) == 2
    extra["win_odds"] = "12"
    with pytest.raises(ValueError, match="conflicting official status/odds"):
        r.result_labels(official, card, archive)
    with pytest.raises(ValueError, match="conflicting official status/odds"):
        clean_market_history({"horses": {}}, [(DAY, {"1": official})])
    official["results"].pop()
    profile = [{"iso": DAY, "pos": "WX", "distance": "2000"}, {"iso": DAY, "pos": "UR", "distance": "1800"}]
    idx = dict(
        results={(DAY, 1): official},
        sect={(DAY, 1): dict(distance=1800, horses=[dict(horse_no=1, horse_id="HK_2019_A001")])},
        horses={"HK_2019_A001": dict(runs=profile)},
    )
    runners = race_inputs(idx, DAY, 1)["runners"]
    assert len(runners) == 1 and runners[0]["today"] == profile[1] and not runners[0]["past"]
    profile.append(dict(profile[-1]))
    with pytest.raises(ValueError, match="ambiguous starts"):
        race_inputs(idx, DAY, 1)
    result["horse_name"] = "馬二(A002)"
    with pytest.raises(ValueError, match="identity"):
        r.result_labels(official, card, archive)


def test_archive_history_selects_starts_before_window_and_excludes_today():
    def run(d, status):
        return dict(
            d=d, status=status, s="turf", dist=1200, pos=2, lbw=2, odds=9, draw=2, cls=3, rating=22, wt=120
        )

    old = [run("2023-12-01", "PU"), run("2023-12-02", "02")]
    withdrawals = [run("2024-01-%02d" % i, "WXNR") for i in range(1, 13)]
    future = [run(DAY, "3"), run("2024-03-01", "1")]
    values = past(old + withdrawals + future, DAY, "turf", 1200, clean=True)
    assert values["n_past"] == 2 and values["days"] == 75 and values["l2_odds"] == 9
    assert past(withdrawals, DAY, "turf", 1200, clean=True)["n_past"] == 0
    assert past(old, DAY, "turf", 1200, clean=True)["days"] == past(old, DAY, "turf", 1200)["days"]
    with pytest.raises(ValueError, match="ambiguous prior"):
        past(old + [old[0]], DAY, "turf", 1200, clean=True)


def test_previous_market_keeps_nonfinish_and_missing_breaks_chain():
    base = dict(horses={"A001": [["2024-01-01", 4]]})

    def meeting(day, status, odds):
        return day, {
            "1": dict(
                race_no=1,
                racedate=day,
                results=[dict(pos=status, horse_no=1, horse_name="馬一(A001)", win_odds=odds)],
            )
        }

    days = [
        meeting("2024-01-01", "1", 4),
        meeting("2024-01-02", "FE", 8),
        meeting("2024-01-03", "WXNR", "---"),
        meeting("2024-01-04", "UR", "---"),
    ]
    v2 = clean_market_history(base, days)
    assert clean_market_history(v2, days) == v2
    assert prev_log_odds("A001", "2024-01-02", v2) == pytest.approx(np.log(4))
    assert prev_log_odds("A001", "2024-01-04", v2) == pytest.approx(np.log(8))
    assert prev_log_odds("A001", "2024-01-05", v2) is None
    with pytest.raises(ValueError, match="conflicting market"):
        clean_market_history(base, [meeting("2024-01-01", "1", 7)])
    with pytest.raises(ValueError, match="missing result horse ID"):
        day, race = days[0]
        race["1"]["results"][0]["horse_name"] = "?"
        clean_market_history(base, [(day, race)])


def test_recover_gap_from_official_anchor_once_and_reject_conflicting_index(tmp_path):
    original = dict(
        Date=DAY, HorseID="A001", Horse="馬一(A001)", RaceNo=1, Rank=2, Odds=4, Jockey="騎", Trainer="練"
    )
    other = dict(original, Date="2024-01-01", HorseID="A002", Horse="馬二(A002)")
    pit = pd.DataFrame([original, other])

    def run(index):
        return dict(
            date="15/02/2024",
            pos="02",
            race_idx=str(index),
            venue_track='跑馬地草地"C"',
            win_odds="4",
            jockey="騎",
            trainer="練",
            draw="2",
            distance="1200",
            actual_wt="123",
            body_wt="1000",
            running_pos="2 2",
            going="好",
            **{"class": "4"},
        )

    src = tmp_path / "horses.gz"
    with gzip.open(src, "wt") as out:
        for code, idx in [("A001", 418), ("A002", 419)]:
            out.write(json.dumps(dict(horse_id="HK_2019_" + code, runs=[run(idx)])) + "\n")
    add = recover_profile_rows(pit, src, {DAY})
    assert len(add) == 1 and add.RaceNo.iloc[0] == 2 and add.HorseID.iloc[0] == "A002"
    merged = pd.concat([pit, add], ignore_index=True)
    assert recover_profile_rows(merged, src, {DAY}).empty
    merged.loc[2, "RaceNo"] = 7
    with pytest.raises(ValueError, match="conflicting official race index"):
        recover_profile_rows(merged, src, {DAY})
    with pytest.raises(ValueError, match="race index"):
        recover_profile_rows(pit, src, {"2023-01-01"})


def test_fold_hides_only_test_labels_and_rejects_date_boundary():
    df = pd.DataFrame(
        dict(
            date=["2020-09-01", "2020-09-02", "2020-09-03", "2020-09-04", "2021-09-01", "2022-12-31"],
            race=range(6),
            n=1,
            pos=[1, 2, 3, 99, 1, 2],
            raw=60,
        )
    )
    frame, ref, cut = fold(df, "2021-09-01", "2022-08-31")
    assert frame.pos.iloc[-1] != frame.pos.iloc[-1] and frame.pos.iloc[-2] == 99
    assert cut == "2020-09-03" and set(ref.part) == {"oof", "test"}
    assert r.dev("2024-07-31") == "2024-07-31"
    with pytest.raises(ValueError, match="outside HK dev"):
        r.dev("2024-08-01")


def test_judge_paired_identity_rejects_a_dropped_runner():
    sample = pd.DataFrame(
        [
            dict(date="2021-09-01", race=1, n=n, pos=n, status=str(n), sp=4.0, season=2021, part="test")
            for n in (1, 2, 3)
        ]
    )
    with pytest.raises(ValueError, match="unpaired official"):
        judge(sample, sample.iloc[1:])


def test_complete_replay_identity_and_atomic_rerun(tmp_path, monkeypatch):
    import assemble as a

    monkeypatch.setattr(a, "OUT", tmp_path)
    monkeypatch.setattr(a, "ROOT", tmp_path)
    monkeypatch.setattr(a, "local", lambda: "tested")
    frozen = tmp_path / "frozen.json"
    cols = ["date", "race", "n", "pos", "raw", "debut", "m_form", "f_optional"]
    frozen.write_text(json.dumps({"training_columns": cols}))
    monkeypatch.setattr(a, "FROZEN", frozen)
    tables = tmp_path / "tables"
    tables.mkdir()
    key = dict(date=DAY, race=1, n=2)
    identity = dict(**key, number=1, id="H", meeting=DAY + "_HappyValley")
    for name, records in [
        ("gap_market", [dict(**key, pos=2, raw=60, debut=0, m_form=57, f_optional=None)]),
        ("runner_keys", [identity]),
    ]:
        pd.DataFrame(records).to_csv(tables / (name + ".csv.gz"), index=False)
    import hashlib

    cards = tmp_path / "dev-cards.jsonl.gz"
    with gzip.open(cards, "wt") as out:
        out.write(json.dumps([identity["meeting"], 1, "card"]) + "\n")
    (tables / "manifest.json").write_text(
        json.dumps(
            dict(
                sha256={f.name: r.digest(f) for f in tables.iterdir()},
                source_sha256={str(cards): r.digest(cards)},
            )
        )
    )
    for d, files in [
        ("results", ["base.jsonl"]),
        ("auxiliary", ["run_style_complete.json"]),
        ("history", ["market_complete.json", "pit_rows_dev.csv.gz"]),
    ]:
        (tmp_path / d).mkdir()
        for fn in files:
            (tmp_path / d / fn).write_bytes(b"dev")
    stamp = r.digest(tmp_path / "results/base.jsonl")
    row = dict(
        card_sha256=hashlib.sha256(b"card").hexdigest(),
        engine="tested",
        feature_version=a.CLEAN_VERSION,
        market=stamp,
        run_style=stamp,
        pit=stamp,
        base=stamp,
        date=DAY,
        meeting=identity["meeting"],
        number=1,
        horses=[dict(n=2, id="H", pos=2, raw=64.5, blend_raw=66, debut=False, m={"form": 58}, f={})],
    )
    src = tmp_path / "replay.jsonl"
    for field, val, error in [
        ("engine", "different", "wrong engine"),
        ("run_style", "wrong", "wrong engine"),
        ("card_sha256", "wrong", "racecard bytes"),
        ("horses", [], "coverage"),
    ]:
        src.write_text(json.dumps(dict(row, **{field: val})))
        with pytest.raises(ValueError, match=error):
            a.assemble(src)
        assert not (tmp_path / "clean").exists()
    src.write_text(json.dumps(row))
    a.assemble(src)
    result = tmp_path / "clean/features.csv.gz"
    h = r.digest(result)
    a.assemble(src)
    assert r.digest(result) == h
    clean = pd.read_csv(result)
    assert clean.raw.iloc[0] == 64.5 and pd.isna(clean.f_optional.iloc[0])


def test_grouped_judge_identical_inputs_and_missing_market_price():
    from study import SEASONS, race_map

    rng = np.random.default_rng(1234)
    days = pd.concat(
        [
            pd.Series(pd.date_range(f"{y}-09-01", periods=24).strftime("%Y-%m-%d"))
            for y in range(2020, 2024)
        ],
        ignore_index=True,
    )
    records = []
    for rid, day in enumerate(days):
        year = int(day[:4])
        raw = rng.normal(60, 3, 7)
        odds = rng.uniform(2, 15, 7)
        pos = rng.permutation(7) + 1
        for n in range(7):
            p = rng.uniform(0.16, 0.72)
            records.append(
                dict(
                    date=day,
                    race=rid + 1,
                    n=n + 1,
                    meeting=day + "_ShaTin",
                    pos=pos[n],
                    status=str(pos[n]),
                    sp=odds[n],
                    blend_raw=raw[n],
                    z=raw[n] / 10,
                    p=p,
                    lt=np.log(p / (1 - p)),
                )
            )
    scored = pd.DataFrame(records)
    frames = []
    for lo, hi in SEASONS:
        year = int(lo[:4])
        for part, left, right in [("test", lo, hi), ("oof", f"{year - 1}-09-01", f"{year - 1}-09-24")]:
            frames.append(scored[scored.date.between(left, right)].assign(season=year, part=part))
    both = pd.concat(frames)
    par = dict(a=0.5, b=0.5, beta0=1, clip=1e-4)
    g = both.iloc[:7].copy()
    g.iloc[0, g.columns.get_loc("sp")] = np.nan
    assert race_map(g, par)[g.race.iloc[0]]["horses"][0]["sp"] is None
    report = judge(both, both.sample(frac=1, random_state=2))
    assert report["races"] == 72 and report["market_gap"]["races"] == 72
    assert report["market_gap"]["delta_ci"] == (0.0, [0.0, 0.0])
    for k in ("win_nll", "blend_top3_nll", "F2_top3_nll", "gold_pp", "good_positional_pp"):
        assert report[k]["ci"] == [0.0, 0.0]
    json.dumps(report, allow_nan=False)


def test_blind_pack_restricts_columns_dates_and_is_reproducible(tmp_path, monkeypatch):
    import study

    cut = "2021-09-01"
    dates = ["2020-09-01", "2020-09-02", "2020-09-03", "2020-09-04", cut, "2022-09-01"]
    df = pd.DataFrame(
        dict(date=dates, race=range(6), n=1, pos=[1, 2, 99, 3, 1, 2], raw=60, x_draw=3, secret_price=8)
    )
    listed = ["date", "race", "n", "pos", "x_draw"]
    approved = tmp_path / "hkjc-views-20261229-pack/manifest.json"
    approved.parent.mkdir()
    approved.write_text(json.dumps({"columns": listed}))
    monkeypatch.setattr(study, "OUT", tmp_path)
    monkeypatch.setattr(study, "SCRATCH", tmp_path)
    monkeypatch.setattr(study, "SEALED_VIEWS", r.digest(approved))
    monkeypatch.setattr(study, "source", lambda arm: df)
    monkeypatch.setattr(study, "SEASONS", [(cut, "2022-08-31")])
    first = study.pack("labels")
    assert not first["upload_authorized"]
    assert first["additional_F2_columns"] == ["raw", "secret_price"]
    actual = pd.read_csv(tmp_path / "views-local-labels" / next(iter(first["files"])))
    assert actual.columns.tolist() == listed and actual.date.max() == cut
    assert actual.loc[actual.date.isin(["2020-09-03", cut]), "pos"].isna().all()
    assert actual.pos.dropna().tolist() == [1, 2, 3]
    assert study.pack("labels") == first


def test_card_cache_repeats_and_refuses_changed_or_foreign_source(tmp_path, monkeypatch):
    root = tmp_path / "root"
    out = tmp_path / "out"
    out.mkdir()
    data = tmp_path / "data"
    day = "2024-02-15"
    meeting = day + "_HappyValley"
    corpus = data / "replay_dev" / meeting
    corpus.mkdir(parents=True)
    (root / "results").mkdir(parents=True)
    (root / "results/base.jsonl").write_text(json.dumps(dict(date=day, meeting=meeting, race=1)))
    path = corpus / "02-15 Race 1 排位表.md"
    card = "日期: 2024-02-15\n場次: 第1場\n地點: 跑馬地\n"
    path.write_text(card)
    for key, value in [("OUT", out), ("ROOT", root), ("DATA", data)]:
        monkeypatch.setattr(r, key, value)
    cache = r.cache_cards()
    assert r.cache_cards() == cache
    h = r.digest(cache)
    path.write_text(card + "負磅: 123\n")
    with pytest.raises(ValueError, match="cache differs"):
        r.cache_cards()
    assert r.digest(cache) == h
    path.write_text(card.replace("第1場", "第2場"))
    with pytest.raises(ValueError, match="identity mismatch"):
        r.cache_cards()

def test_supplement_style_verified_fields_only(monkeypatch):
    import hkjc_pit_sections_build as build
    from hkjc_pit_sections_build import supplement_run_style
    from hkjc_racing_engine.run_style import prior_runs
    day = "2024-02-15"
    rows = pd.DataFrame([
        dict(Date=day, RaceNo=1, Rank=1, HorseID="A", RunningPos="2 1"),
        dict(Date=day, RaceNo=1, Rank=2, HorseID="B", RunningPos="1 2"),
        dict(Date=day, RaceNo=2, Rank=2, HorseID="C", RunningPos="2 2")])
    old = {"version": 1, "horses": {"A": [["2024-01-01", 0.25]]}}
    monkeypatch.setattr(build, "MIN_GAP_STARTS", {day: 2})
    with pytest.raises(ValueError, match="incomplete gap history"):
        supplement_run_style(old, rows.iloc[:0], rows.iloc[:1])
    clean = supplement_run_style(old, rows, rows.iloc[:0])
    assert clean["incomplete_fields"] == [[day, 2]] and "C" not in clean["horses"]
    assert prior_runs("A", day, clean) == [["2024-01-01", 0.25]]
    assert prior_runs("A", "2024-02-16", clean)[-1] == [day, 1.]
    assert supplement_run_style(clean, rows, rows.iloc[:0]) == clean
    tied = rows.iloc[:2].copy()
    tied["Rank"] = 1
    tied["FinishTimeSec"] = 71.4
    assert not supplement_run_style(old, tied, rows.iloc[:0])["incomplete_fields"]
    with pytest.raises(ValueError, match="unconfirmed dead heat"):
        supplement_run_style(old, tied.assign(FinishTimeSec=[71.4, 71.8]), rows.iloc[:0])
    with pytest.raises(ValueError, match="conflicting run style"):
        supplement_run_style(clean, rows.assign(RunningPos="1 1"), rows.iloc[:0])
    with pytest.raises(ValueError, match="overlapping"):
        supplement_run_style(old, rows, rows.iloc[:1])

def test_consumer_handoff_certifies_only_shared_raw_columns(tmp_path, monkeypatch):
    import study
    frame = pd.DataFrame([dict(date=DAY, race=1, n=2, pos=99, raw=60, debut=1,
                               x_draw=3, x_l1_odds=7, f_jockey_score=60)])
    monkeypatch.setattr(study, "OUT", tmp_path)
    monkeypatch.setattr(study, "source", lambda arm: frame)
    monkeypatch.setattr(study, "registered", lambda: {"sha256": {"labels.csv.gz": "verified"}})
    monkeypatch.setattr(study, "approved_views_columns", lambda: ["date", "race", "n", "pos", "debut", "f_jockey_score", "x_draw"])
    original = study.handoff()
    info = json.loads((tmp_path / "exp03/manifest.json").read_text())
    data = pd.read_csv(tmp_path / "exp03/certified_inputs.csv.gz")
    assert data.columns.tolist() == ["date", "race", "n", "pos", "x_draw"]
    assert info["pending_engine_columns"] == ["debut", "f_jockey_score"]
    assert info["parent_sha256"] == original["sha256"] and not info["upload_authorized"]
    assert study.handoff() == original


def test_predict_recipe_uses_only_earlier_labels_and_checks_model_version(tmp_path, monkeypatch):
    import importlib.metadata
    from types import SimpleNamespace
    import study
    dates = ["2020-11-01", "2020-11-02", "2020-11-03", "2020-11-04", "2021-09-05"]
    frame = pd.DataFrame(dict(date=dates, race=range(5), n=1, pos=[2, 99, 5, 1, 1],
                              raw=[10, 20, 30, 40, 50], debut=0))
    fits = []
    class RecordingClassifier:
        def __init__(self, **kwargs):
            assert kwargs == {"random_state": 0, "n_estimators": 2}

        def fit(self, x, y):
            fits.append((x[:, 0].tolist(), y.tolist()))

        def predict_proba(self, x):
            return np.tile([0.6, 0.4], (len(x), 1))

    monkeypatch.setitem(sys.modules, "tabicl", SimpleNamespace(TabICLClassifier=RecordingClassifier))
    monkeypatch.setattr(study, "source", lambda arm: frame)
    monkeypatch.setattr(study, "SEASONS", [("2021-09-01", "2022-08-31")])
    monkeypatch.setattr(importlib.metadata, "version", lambda package: "2.2.0")
    dest = tmp_path / "pred"
    with pytest.raises(ValueError, match="requires tabicl"):
        study.predict("history", dest)
    monkeypatch.setattr(importlib.metadata, "version", lambda package: "2.2.1")
    study.predict("history", dest)
    assert fits == [([10, 20], [1, 0]), ([10, 20, 30, 40], [1, 0, 0, 1])]
    saved = pd.read_csv(dest / "pred.csv")
    assert list(zip(saved.date, saved.part)) == [(dates[2], "oof"), (dates[3], "oof"), (dates[4], "test")]
    before = r.digest(dest / "pred.csv")
    study.predict("history", dest)
    assert r.digest(dest / "pred.csv") == before
