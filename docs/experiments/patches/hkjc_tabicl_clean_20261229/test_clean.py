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


def test_handoff_describes_proof_and_uploaded_raw():
    document = (r.REPO / 'docs/experiments/EXP-20261229-08-hkjc-tabicl-clean.md').read_text()
    assert '以退出碼 3' not in document
    assert '包括 D27 批准嘅 raw' in document
    assert '核對抽樣一致後會附上等值證據' in document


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
    old = tmp_path / "views-local-labels"
    old.mkdir()
    (old / "legacy.txt").write_text("previous evidence")
    first = study.pack("labels")
    assert (old / "legacy.txt").read_text() == "previous evidence"
    assert not first["upload_authorized"]
    assert first["additional_F2_columns"] == ["raw", "secret_price"]
    actual = pd.read_csv(tmp_path / "views-local-wxnr-excluded-labels" / next(iter(first["files"])))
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
    info = json.loads((tmp_path / "exp03-wxnr-excluded/manifest.json").read_text())
    data = pd.read_csv(tmp_path / "exp03-wxnr-excluded/certified_inputs.csv.gz")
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


def test_clean_context_engine_needs_same_tree_or_equivalence_receipt(tmp_path, monkeypatch):
    import assemble
    import check_engine
    import engine_fingerprint
    import study

    monkeypatch.setattr(study, "exclusions", lambda: set())
    for module in (study, check_engine.r):
        monkeypatch.setattr(module, "OUT", tmp_path)
    cols = ["date", "race", "n", "pos", "raw"]
    frozen = tmp_path / "frozen.json"
    frozen.write_text(json.dumps({"training_columns": cols}))
    monkeypatch.setattr(study, "FROZEN", frozen)
    folder = tmp_path / "clean"
    folder.mkdir()
    path = folder / "features.csv.gz"
    pd.DataFrame([dict(date=DAY, race=1, n=1, pos=99, raw=60.5)]).to_csv(path, index=False)
    proof = dict(local="packed", colab="colab", sampled_races=24, sample_differences=0)
    base = dict(engine="colab", feature_version=r.CLEAN_VERSION, engine_proof=proof, sha256={path.name: r.digest(path)})

    def accepted(now, **change):
        (folder / "manifest.json").write_text(json.dumps({**base, **change}))
        monkeypatch.setattr(engine_fingerprint, "local", lambda *a: now)
        try:
            return len(study.source("clean")) == 1
        except ValueError as exc:
            assert "engine context" in str(exc)
            return False

    assert accepted("colab") and accepted("packed")
    assert not accepted("now")
    receipt = dict(packed_local="packed", packed_colab="colab", engine="now", sampled_races=24, differences=0,
                   races=[{}] * 24)
    check_engine.write_receipt(receipt)
    assert accepted("now")
    assert not accepted("now", engine_proof=None) and not accepted("now", engine_proof=dict(proof, local="other"))
    assert not accepted("now", feature_version="old") and not accepted("later")
    for change in (dict(packed_local="other"), dict(engine="other"), dict(sampled_races=23, races=[{}] * 23),
                   dict(differences=1), dict(packed_colab="other"), dict(races=[{}] * 3)):
        (tmp_path / "engine-equivalence/now.json").write_text(json.dumps({**receipt, **change}))
        assert not accepted("now"), change
    # assemble.py stays strict: a proof from the packing tree is refused once the tree has moved on.
    monkeypatch.setattr(assemble, "local", lambda: "now")
    with pytest.raises(ValueError, match="local engine changed"):
        assemble.replay_engine(proof)


def f2_frame(seed=5):
    import pack_f2

    rng = np.random.default_rng(seed)
    order = pack_f2.columns()
    rows, race = [], 0
    for season in range(2020, 2024):
        for i in range(12):
            day = f"{season}-09-{i + 1:02d}" if i != 11 else f"{season + 1}-07-31"
            for size in (6, 8):
                race += 1
                pos = rng.permutation(size) + 1
                if i == 5:
                    pos[pos == size] = 99  # valid non-finisher: an F2 negative
                for j in range(size):
                    row = {c: rng.normal() for c in order}
                    row.update(date=day, race=race, n=j + 1, pos=int(pos[j]), raw=58 + rng.normal(), debut=0,
                               x_field=size, x_hv=i % 2, x_awt=0, x_dist=1200 + 200 * (i % 3), x_l2_lbw=np.nan)
                    rows.append(row)
    return pd.DataFrame(rows)[order]


def test_f2_csv_precision_is_raised_only_when_race_order_changes():
    import pack_f2

    df = pd.DataFrame(dict(race=[1, 1, 2, 2], raw=[60.000001, 60.0000012, 60.000001, 61.0], x=[1.5, np.nan, 2.0, 2.0]))
    digits, broken = pack_f2.precision(df, ["race", "raw", "x"])
    assert digits == 9 and broken == {7: ["raw"], 8: ["raw"]}
    assert pack_f2.precision(df.assign(raw=[60.0, 61.0, 1.0, 2.0]), ["race", "raw", "x"]) == (7, {})


@pytest.fixture(scope="module")
def f2_pack(tmp_path_factory):
    import os
    import subprocess
    import pack_f2

    root = tmp_path_factory.mktemp("f2")
    df = f2_frame()
    (root / "pack").mkdir()
    approved = pack_f2.colab_queue.HKJC_CLEAN_PACKS
    manifest = pack_f2.stage(df, root / "pack", synthetic=True)
    assert pack_f2.colab_queue.HKJC_CLEAN_PACKS == approved
    results = []
    for fold in pack_f2.FOLDS:
        stage = root / "pack" / str(fold)
        out = root / f"result-{fold}"
        res = subprocess.run([sys.executable, stage / "run.py", "--root", stage, "--out", out, "--fake", "-f", "k.json"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "OMP_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        assert res.returncode == 0, res.stderr
        results.append(out)
    return df, root, manifest, results


def test_f2_pack_keeps_frozen_columns_blinds_only_test_and_keeps_99(f2_pack, monkeypatch):
    import pack_f2
    import study

    df, root, manifest, _ = f2_pack
    order = pack_f2.columns()
    assert len(order) == 100 and manifest["columns"] == order and manifest["csv_digits"] == 7
    assert not manifest["upload_authorized"] and manifest["context_sha256"] == study.context_digest(df)
    for lo, hi in study.SEASONS:
        folder = root / "pack" / lo[:4]
        names = sorted(p.name for p in folder.iterdir())
        assert names == manifest["folds"][lo[:4]]["members"] and len(names) <= 20
        files = manifest["folds"][lo[:4]]["files"]
        assert files == {n: r.digest(folder / n) for n in names if n.endswith(".csv")}
        assert all(p.stat().st_size <= 10 * 1024 * 1024 for p in folder.iterdir())
        assert "reference.csv.gz" not in names
        data = pd.concat([pd.read_csv(folder / n) for n in names if n.endswith(".csv")], ignore_index=True)
        assert list(data) == order and data.date.max() <= hi
        expect, label, cut = study.fold(df, lo, hi)
        assert data.loc[data.date >= lo, "pos"].isna().all()
        assert data.loc[data.date < lo, "pos"].notna().all() and data.pos.eq(99).any()
        assert data[data.date >= lo].shape[0] == manifest["folds"][lo[:4]]["counts"]["test"]
        assert manifest["folds"][lo[:4]]["cut"] == cut
        expect = expect.sort_values(["date", "race", "n"]).reset_index(drop=True)
        assert data.raw.tolist() == [float("%.7g" % v) for v in expect.raw]
        text = (folder / "run.py").read_text()
        assert "from hkjc_tabicl_cloud" not in text and "from judge" not in text and "from run_tabicl" not in text
        pack_f2.colab_queue.colab_job.scan_sensitive_file(folder / "run.py")
        # Only the D27 gate can pass these shards: the EXP-03 gate rejects the extra columns.
        monkeypatch.setattr(pack_f2.colab_queue, "HKJC_CLEAN_PACKS", frozenset())
        with pytest.raises(ValueError, match="column not allowed"):
            pack_f2.colab_queue.validate_domain_csv(folder / "dev_0.csv", "hkjc", pack_f2.date.fromisoformat(hi), set())
        monkeypatch.setattr(pack_f2.colab_queue, "HKJC_CLEAN_PACKS", frozenset(files.values()))
        pack_f2.colab_queue.validate_domain_csv(folder / "dev_0.csv", "hkjc", pack_f2.date.fromisoformat(hi), set())
    ref = pd.read_csv(root / "pack/reference.csv.gz")
    assert r.digest(root / "pack/reference.csv.gz") == manifest["reference"]
    assert len(ref) == sum(sum(f["counts"].values()) for f in manifest["folds"].values())


def test_f2_fold_fits_exactly_the_original_run_tabicl_rows(f2_pack, monkeypatch, tmp_path):
    import importlib.util
    import study
    from hkjc_tabicl_cloud import feats

    df, root, _, _ = f2_pack
    folder = root / "pack/2022"
    spec = importlib.util.spec_from_file_location("generated_f2_2022", folder / "run.py")
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)
    trained, predicted = [], []

    class Recorder:
        def fit(self, x, y):
            trained.append((x, y))

        def predict_proba(self, x):
            predicted.append(x)
            return np.tile([0.7, 0.3], (len(x), 1))

    monkeypatch.setattr(cloud, "classifier", lambda fake: Recorder())
    cloud.run(folder, tmp_path, True)
    shards = pd.concat([pd.read_csv(folder / n) for n in cloud.PLAN["files"]], ignore_index=True)
    # Original F2 recipe (run_tabicl.main), applied to the uploaded rows.
    lo, hi = "2022-09-01", "2023-08-31"
    X = feats(shards, "F2")
    tr = (shards.date < lo).to_numpy()
    te = ((shards.date >= lo) & (shards.date <= hi)).to_numpy()
    days = sorted(shards.date[tr].unique())
    cut = days[int(len(days) * 0.7)]
    a, b = tr & (shards.date < cut).to_numpy(), tr & (shards.date >= cut).to_numpy()
    y = (shards.pos <= 3).astype(int).to_numpy()
    assert cut == cloud.PLAN["cut"] and X.dtype == np.float32 and X.shape[1] == 2 * 96 - 4
    for (x_fit, y_fit), x_pred, fit, pred in zip(trained, predicted, (a, tr), (b, te)):
        np.testing.assert_array_equal(x_fit, X[fit])
        np.testing.assert_array_equal(y_fit, y[fit])
        np.testing.assert_array_equal(x_pred, X[pred])
    assert (trained[0][1][shards.pos[a].eq(99).to_numpy()] == 0).all()
    full = feats(df[df.date <= hi].sort_values(["date", "race", "n"]).reset_index(drop=True), "F2")
    np.testing.assert_allclose(X, full, rtol=1e-6, atol=1e-5)  # %.7g only rounds; race order proven separately
    assert study.SEASONS[1] == (lo, hi)


def test_f2_join_gives_study_inputs_predictions_and_refuses_bad_results(f2_pack, tmp_path):
    import shutil
    import pack_f2
    import study

    df, root, manifest, results = f2_pack
    meta = pack_f2.join(root / "pack", results, tmp_path / "pred", synthetic=True)
    path = tmp_path / "pred/pred.csv"
    stamp = json.loads((tmp_path / "pred/manifest.json").read_text())
    assert stamp == meta == dict(arm="clean", tabicl="2.2.1", random_state=0, n_estimators=2,
                                 pred_sha256=r.digest(path), context_sha256=study.context_digest(df))
    pred = pd.read_csv(path)
    assert "pos" not in pd.read_csv(results[0] / "pred.csv") and "raw" not in pd.read_csv(results[0] / "pred.csv")
    # The first half of study.inputs(): every fold label matched one-to-one.
    keys = [*study.KEY, "season", "part"]
    exp = pd.concat([study.fold(df, lo, hi)[1] for lo, hi in study.SEASONS], ignore_index=True)
    both = exp.merge(pred[[*keys, "p"]], on=keys, how="outer", validate="one_to_one", indicator=True)
    assert both._merge.eq("both").all() and both.p.between(0, 1).all()
    assert pack_f2.join(root / "pack", results, tmp_path / "pred", synthetic=True) == meta
    with pytest.raises(ValueError, match="duplicate"):
        pack_f2.join(root / "pack", [results[0], results[1], results[1]], tmp_path / "x", synthetic=True)
    with pytest.raises(ValueError, match="missing season"):
        pack_f2.join(root / "pack", results[:2], tmp_path / "x", synthetic=True)
    broken = shutil.copytree(results[2], tmp_path / "broken")
    rows = pd.read_csv(broken / "pred.csv").iloc[1:]
    rows.to_csv(broken / "pred.csv", index=False)
    with pytest.raises(ValueError, match="checkpoint"):
        pack_f2.join(root / "pack", [*results[:2], broken], tmp_path / "y", synthetic=True)
    summary = json.loads((broken / "summary.json").read_text())
    (broken / "summary.json").write_text(json.dumps(dict(summary, pred=r.digest(broken / "pred.csv"))))
    with pytest.raises(ValueError, match="cover different runners"):
        pack_f2.join(root / "pack", [*results[:2], broken], tmp_path / "z", synthetic=True)
    with pytest.raises(ValueError, match="pack mode"):
        pack_f2.join(root / "pack", results, tmp_path / "w", synthetic=False)


def test_smoke_samples_are_isolated_by_engine(tmp_path, monkeypatch):
    import verify_release
    folder = tmp_path / 'smoke'
    folder.mkdir()
    old = folder / '2021-10-20-R3.jsonl'
    old.write_text('old evidence')
    monkeypatch.setattr(verify_release, 'local', lambda root=None: 'newfingerprint')
    def replay(cmd, **kwargs):
        target = Path(cmd[cmd.index('--out') + 1])
        target.write_text('new evidence')
    monkeypatch.setattr(verify_release.subprocess, 'run', replay)
    path = verify_release.sample(verify_release.REPO, folder, '2021-10-20', 3, False)
    assert path.parent == folder / 'newfingerprint'
    assert path.read_text() == 'new evidence'
    assert old.read_text() == 'old evidence'


def test_excluded_wxnr_races_and_unknown_card_mismatch():
    import study
    rows = pd.DataFrame({'date': ['2021-10-20', '2021-10-20', '2022-02-12', '2022-02-13'],
                         'race': [10, 11, 12, 13], 'number': [3, 4, 5, 5]})
    assert study.excluded_race_ids(rows) == {10, 12}
    card = {1: {'horse_name': '馬一', 'hkjc_horse_id': 'HK_2019_A001'}}
    labels = {1: (99, False, 'WXNR', None)}
    r.check_wxnr_card('2021-10-20', 3, card, labels)
    with pytest.raises(ValueError, match='WXNR'):
        r.check_wxnr_card('2021-10-21', 3, card, labels)
    r.check_wxnr_card('2021-10-21', 3, {1: {'horse_name': '馬一 (退出)'}}, labels)


def test_release_probe_name_distinguishes_release():
    import verify_release
    m = dict(release='a' * 40, patch_sha256='b' * 64, worktree_candidate='c', candidate_engine='d')
    assert verify_release.probe_name(m) != verify_release.probe_name(dict(m, release='e' * 40))


def test_diagnostic_baseline_can_read_excluded_sample_without_including_it_in_study(tmp_path, monkeypatch):
    import study
    rows = pd.DataFrame([dict(date='2021-10-20', race=941, n=1, pos=1, raw=60),
                         dict(date='2021-10-21', race=942, n=1, pos=2, raw=61)])
    path = tmp_path / 'train.csv'
    rows.to_csv(path, index=False)
    frozen = tmp_path / 'frozen.json'
    frozen.write_text(json.dumps(dict(training_columns=list(rows.columns), training_sha256={path.name: r.digest(path)})))
    monkeypatch.setattr(study, 'FROZEN', frozen)
    monkeypatch.setattr(study, 'TRAIN', tmp_path)
    monkeypatch.setattr(study, 'exclusions', lambda: {941})
    assert study.source('baseline').race.tolist() == [942]
    assert study.source('baseline', diagnostic_include_excluded=True).race.tolist() == [941, 942]
    with pytest.raises(ValueError, match='only available for baseline'):
        study.source('clean', diagnostic_include_excluded=True)
