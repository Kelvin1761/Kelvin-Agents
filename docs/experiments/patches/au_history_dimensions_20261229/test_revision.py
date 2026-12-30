import json

import pandas as pd
import pytest

import history
import judge
from remote import GROUPS
from test_study import power_fixture, synthetic


def test_family_and_joint_ranking():
    decision = judge.judge(power_fixture())
    assert decision["family_size"] == 19
    assert "joint/current" in decision["holm"] and "joint/more_data" not in decision["holm"]
    assert not any("sectional" in d for d in decision["holm"])
    assert "prior_runner_l600" not in GROUPS["joint"]
    from remote import JOINT_DIMS

    rows = synthetic().iloc[:8].copy()
    rows["ability"] = 60.0
    for d in JOINT_DIMS:
        rows[judge.DISPLAY.get(d, "m_" + d)] = rows.horse_no + 55.0
    rows["history"] = 1 - rows.horse_no / 10
    out = judge.versions(rows, "joint", "current")
    assert out.right.iloc[0] > 60 > out.right.iloc[-1]
    assert out.left.eq(60).all() and out.right.mean() == pytest.approx(60)


def test_blend_is_safety_only():
    base = {
        "rank": {
            "days": 30,
            "verdict": "REJECT",
            "checks": {"auc_guardrail": True},
            "dlogloss": [-0.0001, -0.0004, 0.0001],
        },
        "market": {"fit_failures": [], "paired": {"gap_change": {"days": 30, "dll_per_race": 0.0}}},
    }
    assert judge.blend_safe(base)
    for triple in ([0.0001, -0.0001, 0.0002], [0, 0.01, 0.03], [float("nan"), 0, 0]):
        assert not judge.blend_safe(dict(base, rank=dict(base["rank"], dlogloss=triple)))
    assert judge.blend_safe(dict(base, market={}))
    assert judge.blend_safe(dict(base, rank=dict(base["rank"], checks={"auc_guardrail": False})))


def test_conflict_date_independent_of_file_order_and_weight_quarantine(tmp_path):
    from itertools import permutations

    k = history.Key("2026-05-01", "belmont", 1, False, "a")
    for perm in permutations([(2, 58), (4, 56.5), (7, 58)]):
        c = history.Census()
        for day, weight in perm:
            c.add(k, f"2026-05-0{day}", {"weight": weight, "finish": 2}, origin=str(day))
        assert c.prior(k, "2026-05-04")["weight"] == 58
        assert not c.prior(k, "2026-05-05")
        audit = history.report(c, tmp_path)
        assert audit["rejection_classes"]["weight_basis_unverified_only"] == 1
    assert history.surface("G4") == history.surface("4") == history.surface("Good (4)")
    assert history.surface("S5") == history.surface("Soft5")
    assert history.surface("G8") != history.surface("Heavy8")


def test_mobile_monthly_denominator_includes_missing_conflict_and_retries(tmp_path, monkeypatch):
    root = tmp_path / "pages"
    days = ("2026-11-20", "2026-11-21", "2026-11-24")
    for day in days:
        (root / day).mkdir(parents=True)
    monkeypatch.setattr(history.mobile, "store_dir", lambda root_: root)

    def pages(day, root_):
        assert day <= history.END
        split = {c: 12.0 for c in history.TAIL}
        good = dict(
            date="2026-06-12",
            track="Belmont",
            distance=1200,
            starters=10,
            pos=1,
            split=split,
            kmh={c: 60.0 for c in split},
        )
        altered = dict(good, split={c: 11.0 for c in split}, kmh={c: 720 / 11 for c in split})
        return [
            dict(
                day=day,
                event_id="1",
                fetched_at=day + "T01:00:00+00:00",
                runners=[
                    dict(name="a", runs=[good]),
                    dict(name="b", runs=[dict(good, split={})]),
                    dict(name="c", runs=[good if day == days[0] else altered]),
                ],
            )
        ]

    monkeypatch.setattr(history.mobile, "load_day", pages)
    for _ in range(2):
        c = history.Census()
        history.add_mobile(c, root)
        history.report(c, tmp_path)
        row = pd.read_csv(tmp_path / "mobile_monthly.csv").iloc[0]
        assert (row.starts, row.three_cells, row.conflicting, row.observations) == (3, 1, 1, 6)


def test_reproducible_baseline_and_direct_windows():
    from baselines import verify_mixed

    row = {"meeting": "test", "race": 1, "date": "2026-09-01", "rows": [{"n": 1, "ability": 50.0}]}
    verify_mixed([row], [row])
    for bad in ([], [dict(row, rows=[{"n": 2, "ability": 50.0}])]):
        with pytest.raises(ValueError):
            verify_mixed([row], bad)
    from history import direct_results

    k = history.Key("2026-08-01", "ascot", 1, False, "a")
    c = history.Census()
    c.add(k, k.day, {"finish": 1}, "raw")
    c.add(k, k.day, {"finish": 1}, "raw")
    res = direct_results(c)
    assert res["2026-08-01"]["raw_races"] == 0
    assert res["2026-08-05"]["raw_races"] == 1


def test_predev_seals_exclude_opening_day_and_duplicate_names(tmp_path, monkeypatch):
    import sealed

    root = tmp_path / "root"
    for meeting in ("2026-08-04 Ascot Race 1-8", "2026-08-05 Ascot Race 1-8", "2026-11-24 Ascot Race 1-8"):
        (root / "Archive" / meeting).mkdir(parents=True)

    class Reader:
        def select_prerace_snapshot(self, folder, platform):
            assert folder.name.startswith("2026-08-04")
            return None, None, None

    monkeypatch.setattr(sealed, "_core", lambda: Reader())
    sealed.collect(root, None, tmp_path)
    assert json.loads((tmp_path / "predev_sealed_audit.json").read_text())["no_prerace_snapshot"] == 1


def test_daily_resume_matches_uninterrupted_and_rejects_damaged_checkpoint(tmp_path):
    from local import predict_days
    from remote import predict

    t = synthetic()
    assert not predict_days(t, "track", tmp_path, limit=1)
    assert not (tmp_path / "track.csv").exists()
    assert predict_days(t, "track", tmp_path)
    pd.testing.assert_frame_equal(pd.read_csv(tmp_path / "track.csv"), predict(t, "track"))
    first = tmp_path / "track" / "2026-08-05.json"
    record = json.loads(first.read_text())
    record["csv"] = record["csv"].replace("Ascot", "Wrong")
    first.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="checkpoint"):
        predict_days(t, "track", tmp_path)


def test_packaged_schema_omits_audit_only_tail():
    from remote import MODEL_COLUMNS, predict

    assert "prior_runner_l600" not in MODEL_COLUMNS
    t = synthetic()
    pd.testing.assert_frame_equal(predict(t, "joint"), predict(t[list(MODEL_COLUMNS)], "joint"))


def test_old_mixed_receipt_rejected_before_candidate_io():
    from pack import power_rate

    receipt = power_fixture(5)
    receipt["baseline_sha256"] = "64e4a9ffc7cd3b6dc94e4ff5c71657d2054902e7d59d5378adb556a27230c16f"
    with pytest.raises(ValueError, match="baseline"):
        power_rate(receipt)


def test_late_page_inventory_projects_only_past_dev_runs(tmp_path, monkeypatch):
    import history

    day = "2026-12-01"
    store = tmp_path / "mobile"
    (store / day).mkdir(parents=True)

    # Only the historical date may be inspected before the holdout filter.
    class OutOfScope(dict):
        def get(self, key, *args):
            if key != "date":
                raise AssertionError("out-of-window data read")
            return "2026-11-24"

    cells = dict.fromkeys(history.TAIL, 12.0)
    good = dict(
        date="2026-11-23",
        distance=1200,
        track="Belmont",
        split=cells,
        kmh=dict.fromkeys(cells, 60.0),
        starters=8,
        pos=4,
    )
    page = dict(
        day=day,
        event_id=1,
        fetched_at=day + "T12:30:00+11:00",
        runners=[dict(name="A", number=1, runs=[OutOfScope(), good])],
    )
    monkeypatch.setattr(history.mobile, "load_day", lambda *_: [page])
    monkeypatch.setattr(history.mobile, "store_dir", lambda *_: store)
    for _ in range(2):
        history.later_inventory(tmp_path, tmp_path)
        result = pd.read_csv(tmp_path / "mobile_monthly_retrospective.csv")
        assert list(result.old_race_month) == ["2026-11"] and list(result.three_cells) == [1]
    assert not (tmp_path / "panel.csv.gz").exists()


def test_local_gate_needs_matching_panel_and_day_complete_predictions(tmp_path, monkeypatch):
    from pack import panel_digest
    from local import run_local

    r = power_fixture(3)
    r["by_dimension"] = {d: dict(available=0, total=10, historical=0, coverage=0.0, runs=[]) for d in GROUPS}
    r["by_dimension"]["joint"] = dict(available=10, total=10, historical=200, coverage=0.5, runs=r["runs"])
    table = synthetic()
    file = tmp_path / "panel.csv.gz"
    table.to_csv(file, index=False)
    with pytest.raises(ValueError, match="different panel"):
        run_local(tmp_path, r, None, None, None)
    r["panel_sha256"] = panel_digest(file)

    table.loc[table.date >= "2026-08-05", ["race_id", "horse_no"]].assign(bsp=4.0).to_csv(
        tmp_path / "dev-bsp.csv", index=False
    )

    def evaluate(receipt, features, labels, tabicl, pred, checkpoint, bsp):
        data = pd.read_csv(pred / "joint.csv")
        assert data.dimension.eq("joint").all() and data.recent.isna().all()
        assert len(data) == 400 and len(list((pred / "joint").glob("*.json"))) == 2
        return {"family_size": 19}

    monkeypatch.setattr(judge, "judge", evaluate)
    for _ in range(2):
        assert run_local(tmp_path, r, None, None, None)["family_size"] == 19


def test_bsp_supplement_uses_only_frozen_days(tmp_path, monkeypatch):
    import au_bsp
    from baselines import bsp_prices

    day = "2026-08-05"
    csvdir = tmp_path / "csv"
    csvdir.mkdir()
    (csvdir / "dwbfpricesauswin05082026.csv").write_text("old")
    (csvdir / "dwbfpricesauswin24112026.csv").write_bytes(b"\xff")
    log = tmp_path / "log"
    (log / day).mkdir(parents=True)
    (log / "2026-11-24").mkdir()
    monkeypatch.setattr(au_bsp, "LOG_ROOT", log)
    monkeypatch.setattr(au_bsp, "default_csv_dirs", lambda: [csvdir])

    def load(folder, dirs):
        assert not (folder / "2026-11-24").exists()
        assert [p.name for p in dirs[0].iterdir()] == ["dwbfpricesauswin05082026.csv"]
        return {(day, "ascot", 1, "alpha"): {"win": 3.5}}

    monkeypatch.setattr(au_bsp, "load_all", load)
    t = pd.DataFrame([dict(date=day, race_id=day + "|Ascot|1", horse_no=1, horse="Alpha")])
    out = bsp_prices(t, tmp_path)
    assert list(out.bsp) == [3.5]
    with pytest.raises(ValueError, match="dev"):
        bsp_prices(t.assign(date="2026-11-24"), tmp_path)


def test_spaced_formguide_preserves_grade_and_mixed_surfaces_stay_distinct():
    from collections import Counter
    from test_history import card, LINE

    def parsed(going):
        return next(history.form_rows(card(LINE.replace("cond:Good", "cond:" + going)), "2025-08-01", Counter()))[1]

    assert parsed("Good (4)")["grade"] == 4
    assert parsed("Good to Soft")["going"] != parsed("Good")["going"]
    assert parsed("G8")["going"] != parsed("Heavy8")["going"]


def test_mobile_inventory_does_not_stitch_partial_copies(tmp_path, monkeypatch):
    store = tmp_path / "mobile"
    (store / "2026-11-20").mkdir(parents=True)
    base = dict(date="2026-07-01", track="Ascot", distance=1200, starters=8, pos="3")

    def measured(**cells):
        return dict(base, split=cells, kmh={k: 720 / v for k, v in cells.items()})

    full = measured(**dict.fromkeys(history.TAIL, 12.0))
    partial = measured(Fnsh=11.0)
    compatible = dict(measured(Fnsh=12.0), starters=None)
    page = dict(
        day="2026-11-20",
        fetched_at="2026-11-20T01:00:00+11:00",
        runners=[
            dict(name="A", runs=[full, partial]),
            dict(name="B", runs=[full, compatible]),
            dict(name="C", runs=[partial, measured(**{"400m": 12.0, "200m": 12.0})]),
        ],
    )
    monkeypatch.setattr(history.mobile, "store_dir", lambda *_: store)
    monkeypatch.setattr(history.mobile, "load_day", lambda *_: [page])
    history.later_inventory(tmp_path, tmp_path)
    row = pd.read_csv(tmp_path / "mobile_monthly_retrospective.csv").iloc[0]
    assert (row.starts, row.three_cells, row.conflicting) == (3, 1, 1)
    # Which runner conflicts matters even if the aggregate count happens to cancel.
    page["runners"] = page["runners"][:1]
    history.later_inventory(tmp_path, tmp_path)
    assert pd.read_csv(tmp_path / "mobile_monthly_retrospective.csv").iloc[0].conflicting == 1


def test_late_partial_split_disagreement_quarantines_only_from_observation_day(tmp_path, monkeypatch):
    store = tmp_path / "mobile"
    days = ("2026-11-20", "2026-11-21")
    for d in days:
        (store / d).mkdir(parents=True)
    key = history.Key("2026-07-01", "ascot", 1, False, "alpha")
    c = history.Census()
    c.add(key, key.day, {"distance": 1200, "starters": 8, "finish": 3})

    def pages(day, _):
        cells = dict.fromkeys(history.TAIL, 12.0) if day == days[0] else {"Fnsh": 11.0}
        run = dict(
            date=key.day,
            track="Ascot",
            distance=1200,
            starters=8,
            pos=3,
            split=cells,
            kmh={k: 720 / v for k, v in cells.items()},
        )
        return [dict(day=day, fetched_at=day + "T01:00:00+11:00", runners=[dict(name="Alpha", runs=[run])])]

    monkeypatch.setattr(history.mobile, "load_day", pages)
    monkeypatch.setattr(history.mobile, "store_dir", lambda _: store)
    history.add_mobile(c, tmp_path)
    assert c.prior(key, "2026-11-21")["runner_l600"] == 36.0
    assert c.prior(key, "2026-11-22") == {}


def test_judge_only_opens_registered_contrasts_and_resumes(tmp_path, monkeypatch):
    from history import EXTRA_LABELS
    from remote import KEY, START

    days = list(pd.date_range(START, periods=110).strftime("%Y-%m-%d"))
    features = pd.DataFrame([(d, f"{d}|Ascot|1", n) for d in days for n in (1, 2)], columns=["date", *KEY])
    labels = features[KEY].assign(finish_pos=features.horse_no, sp=4.0)
    extras = pd.DataFrame(sorted(EXTRA_LABELS), columns=KEY).assign(finish_pos=1, sp=2.0)
    tab = features[features.date.isin(days[60:])][KEY].assign(p_win=0.5)
    files = [tmp_path / (name + ".csv") for name in ("features", "labels", "tabicl")]
    for table, file in zip((features, pd.concat([labels, extras]), tab), files):
        table.to_csv(file, index=False)
    monkeypatch.setattr(judge, "require_frozen", lambda *_: None)
    r = power_fixture(3)
    r["by_dimension"] = {d: dict(available=0, total=220, historical=0, coverage=0.0, runs=[]) for d in GROUPS}
    r["by_dimension"]["joint"] = dict(available=220, total=220, historical=200, coverage=0.5, runs=r["runs"])
    features[KEY].assign(dimension="joint", history=0.5, recent=None).to_csv(tmp_path / "joint.csv", index=False)
    calls = []

    def compare(rows, dim, contrast, mix_days, mix, params, checkpoint=None):
        calls.append((dim, contrast))
        assert rows.date.nunique() == 110 and len(mix_days) == 50 and len(mix) == 100
        return {"guards_met": True}, 0.001

    monkeypatch.setattr(judge, "compare_contrast", compare)
    for _ in range(2):
        result = judge.judge(r, *files, tmp_path, checkpoint=tmp_path / "judgements")
        assert list(result["results"]) == ["joint/current"] and len(result["holm"]) == 19
        assert result["holm"]["joint/current"] == pytest.approx(0.019)
    assert calls == [("joint", "current")]


def test_interrupted_market_ruler_resumes_completed_rank(tmp_path, monkeypatch):
    t = synthetic().assign(left=60.0, right=61.0, sp=4.0)
    calls = []

    def rank(*_, **kw):
        calls.append(kw["nnull"])
        return {"verdict": "REJECT"}

    monkeypatch.setattr(judge.ruler, "evaluate", rank)

    def interrupt(*_, **kw):
        raise TimeoutError

    monkeypatch.setattr(judge.market_ruler, "evaluate", interrupt)
    with pytest.raises(TimeoutError):
        judge.compare(t, "left", "right", tmp_path)
    monkeypatch.setattr(judge.market_ruler, "evaluate", lambda *_, **kw: {"fit_failures": []})
    assert not judge.compare(t, "left", "right", tmp_path)["pass_chase"]
    assert calls == [200]


def test_previous_day_card_rebuild_rejects_ambiguous_and_unknown_draws():
    from sealed import card_draw

    rows = ["RACE 1 — 1200m | BM64"] + [f"{i}. Horse {i} ({i})" for i in range(1, 9)]
    values = card_draw(rows, "Ascot", 1)
    assert len(values) == 8 and values[0][2] > 60 > values[-1][2]
    assert card_draw(rows + ["10. Withdrawn - status:Scratched"], "Ascot", 1) == values
    assert not card_draw(rows + ["1. Horse 1 - status:Scratched"], "Ascot", 1)
    assert not card_draw(rows + ["9. Horse Nine (?)"], "Ascot", 1)
    assert not card_draw(rows + [rows[-1]], "Ascot", 1)
    assert not card_draw(rows, "Ascot", 2)
    assert {v[2] for v in card_draw(rows, "Flemington", 1)} == {60}


def test_predev_cards_local_midnight_identity_and_repeat(tmp_path):
    import csv
    import gzip
    import os
    from datetime import datetime
    from sealed import predev_cards

    name = "2026-07-01 Ascot Race 1-3"
    folder = tmp_path / name
    folder.mkdir()
    body = "\n".join(f"{i}. Horse {i} ({i})" for i in range(1, 9))
    for race, timestamp in (
        (1, "2026-06-30T23:59:59+10:00"),
        (2, "2026-07-01T00:00:00+10:00"),
        (3, "2026-06-30T18:00:00+10:00"),
    ):
        path = folder / f"07-01 Race {race} Racecard.md"
        path.write_text(f"RACE {race} — 1200m | BM64\n" + body)
        ts = datetime.fromisoformat(timestamp).timestamp()
        os.utime(path, (ts, ts))
    duplicate = tmp_path / "Archive" / name
    duplicate.mkdir(parents=True)
    (duplicate / "07-01 Race 3 Racecard.md").write_text("")
    with gzip.open(tmp_path / "predev_sealed.csv.gz", "wt") as f:
        w = csv.writer(f)
        w.writerow(["race_id", "horse_no", "horse", "pace_map_score"])
        w.writerow([f"2026-07-01|{name}|1", 1, history.normalize_horse_name("Horse 1"), 62.0])
        w.writerow([f"2026-07-01|{name}|1", 2, "wronghorse", 61.0])
    for _ in range(2):
        predev_cards(tmp_path, tmp_path)
        report = json.loads((tmp_path / "predev_cards_audit.json").read_text())
        assert report["files"] == dict(card_rebuilt_races=1, card_same_day_or_later=1, card_duplicate_file=1)
        x = report["features"]["card/pace_map_score"]
        assert (x["rebuilt"], x["compared"]) == (8, 1)


def test_progress_counts_only_current_run_and_completed_contrasts(tmp_path):
    from local import progress_report

    arm = tmp_path / "joint"
    arm.mkdir()
    (arm / "2026-08-05.json").write_text("{}")
    (arm / "2026-08-06.json.tmp").write_text("unfinished")
    judgements = tmp_path / "judgements"
    phase = judgements / "joint-current" / "engine"
    phase.mkdir(parents=True)
    (phase / "rank.json").write_text("{}")
    (judgements / "sectional-current.json").write_text("{}")
    summary = progress_report(tmp_path, ["joint"])
    assert summary["daily_checkpoints"] == {"joint": 1}
    assert summary["completed_contrasts"] == []
    assert summary["completed_rulers"] == ["joint-current/engine/rank"]
    assert summary["family_size"] == 19
    (judgements / "joint-current.json").write_text("[]")
    assert progress_report(tmp_path, ["joint"])["completed_contrasts"] == ["joint/current"]


def test_claim_basis_requires_preexisting_card_runner_and_both_weights(tmp_path):
    import os
    from datetime import datetime

    root = tmp_path / "AU"
    folder = root / "Archive" / "2026-06-27 Rosehill Gardens Race 1-8"
    folder.mkdir(parents=True)
    file = folder / "06-27 Race 6 Racecard.md"
    file.write_text(
        "RACE 6 — 2400m | BM80\n2. Black Run (1)\nTrainer: A | Jockey: Braith Nock | Weight: 58kg (Base 59.5kg, Claim -1.5kg) | Age: 5 | Rating: 89\n"
    )

    def stamp(day):
        ts = datetime.fromisoformat(day + "T12:00:00+10:00").timestamp()
        os.utime(file, (ts, ts))

    file.write_text(file.read_text() + "3. Other - status:Scratched\n")
    stamp("2026-06-26")
    key = history.Key("2026-06-27", "rosehillgardens", 6, False, "blackrun")
    for _ in range(2):
        c = history.Census()
        c.claims = history.card_claims(root)
        for weight, seen in ((59.5, key.day), (58, "2026-07-05")):
            c.add(key, seen, dict(weight=weight, barrier=1, jockey="braith nock", finish=6))
        assert c.prior(key, "2026-07-06")["weight"] == 59.5
        c.add(key, "2026-07-07", dict(weight=57.5, barrier=1, jockey="braith nock"))
        assert not c.prior(key, "2026-07-08")
    for jockey, barrier, modified in (
        ("other", 1, "2026-06-26"),
        ("braith nock", 2, "2026-06-26"),
        ("braith nock", 1, "2026-06-28"),
    ):
        stamp(modified)
        c = history.Census()
        c.claims = history.card_claims(root)
        for weight in (58, 59.5):
            c.add(key, "2026-07-05", dict(weight=weight, barrier=barrier, jockey=jockey))
        assert not c.prior(key, "2026-07-06")


def test_early_earned_work_reused_by_full_family_only(tmp_path, monkeypatch):
    import local
    import pack

    t = synthetic()
    t.to_csv(tmp_path / "panel.csv.gz", index=False)
    t.loc[t.date >= history.CLEAN_SINCE, ["race_id", "horse_no"]].assign(bsp=4.0).to_csv(
        tmp_path / "dev-bsp.csv", index=False
    )
    receipt = power_fixture(3)
    receipt["panel_sha256"] = pack.panel_digest(tmp_path / "panel.csv.gz")
    receipt["by_dimension"] = {}
    observed = []

    def simulate(base, panel, cache, on_dimension):
        for d in sorted(GROUPS, key=lambda x: x != "joint"):
            receipt["by_dimension"][d] = (
                dict(available=10, total=10, historical=3, coverage=0.5, runs=receipt["runs"])
                if d == "joint"
                else dict(available=0, total=10, historical=0, coverage=0.0, runs=[])
            )
            if len(receipt["by_dimension"]) < len(GROUPS):
                with pytest.raises(ValueError, match="missing dimension"):
                    pack.opened_dimensions(receipt)
            location, _ = local.run_location(tmp_path, receipt)
            # Substitute a previously finished synthetic official rank. This test checks scheduling.
            path = location / "judgements" / "joint-current" / "engine" / "rank.json"
            local.dump(path, {"verdict": "REJECT"})
            on_dimension(receipt, d, t)
            observed.append(location)
        return receipt

    monkeypatch.setattr(pack, "precheck", simulate)
    monkeypatch.setattr(judge, "judge", lambda *_, **kwargs: {"family_size": 19})
    assert local.screen_and_run(tmp_path, None, None, None) == {"family_size": 19}
    assert len(set(observed)) == 1
    assert (observed[0] / "joint.csv").exists() and not (observed[0] / "track.csv").exists()
    assert json.loads((tmp_path / "power.json").read_text()) == receipt


def test_modern_claim_requires_explicit_carried_and_consistent_arithmetic(tmp_path):
    import os
    from datetime import datetime

    meeting = tmp_path / "2026-06-27 Rosehill Gardens Race 1-2"
    meeting.mkdir()
    path = meeting / "06-27 Race 1 Racecard.md"
    header = "RACE 1 — 1000m | Open\n1. Alpha (3)\nTrainer: A | Jockey: B | Weight: "
    key = history.Key("2026-06-27", "rosehillgardens", 1, False, "alpha")
    for value, correct in (
        ("60.0kg (Claim 1.5kg, Carried 58.5kg)", True),
        ("60kg", False),
        ("60kg (Claim 2kg, Carried 58.5kg)", False),
    ):
        path.write_text(header + value + " | Age: 5 | Rating: 80\n")
        ts = datetime.fromisoformat("2026-06-27T23:59:59+10:00").timestamp()
        os.utime(path, (ts, ts))
        proof = history.card_claims(tmp_path).get(key)
        assert proof == (("b", 3, 60.0, 58.5) if correct else None)


def test_overview_uses_current_inventory_and_progress(tmp_path):
    from overview import LABEL, render
    from remote import START, END

    def write(name, obj):
        (tmp_path / name).write_text(json.dumps(obj))

    counts = {START: {"races": 3, "runners": 6}, END: {"races": 5}}
    write(
        "cohorts.json",
        dict(
            predev_training={k: counts for k in LABEL},
            joint_dev_races=12,
            dated_form_only_prior_and_label=counts,
            observed_individual_splits={"runners": 77},
        ),
    )
    groups = {k: {"races": 12, "earliest": START} for k in LABEL}
    write("panel_audit.json", {"groups": {"dev": groups, "historical": groups}})
    write("baselines.json", {"engine": {"scored_days": 90, "races": 100}, "blend": {"scored_days": 30}})
    write("bsp_coverage.json", {"races": 111})
    ratio = {"within_tolerance": 3, "compared": 5}
    write(
        "reconciliation.json",
        {
            "features": {
                "ability_score": {"replay_vs_sealed": ratio},
                "form_quality_score": {"history_vs_sealed": ratio},
                "pace_map_score": {"history_vs_replay": ratio, "history_vs_sealed": ratio},
            }
        },
    )
    write("predev_sealed_audit.json", {"meetings": 3, "legacy_no_hash": 3})
    write(
        "predev_cards_audit.json",
        {
            "files": {"card_rebuilt_races": 2},
            "features": {"card/pace_map_score": {"rebuilt": 5}, "logic/distance_score": {"rebuilt": 1}},
        },
    )
    write("direct-results.json", {day: {"raw_races": 1} for day in (START, "2026-08-01")})
    survival = {"raw_runners": 10, "also_in_formguide": 2}
    write(
        "audit.json",
        {
            "before_dev": {"races": 6, "runners": 23, "explicit_complete": 1, "single_seen_runner": 2},
            "raw_form_survival": {"placed": survival, "unplaced": survival},
        },
    )
    for name in ("mobile_monthly.csv", "mobile_monthly_retrospective.csv"):
        (tmp_path / name).write_text("starts,three_cells\n10,8\n")
    (tmp_path / "mobile_retrospective.json").write_text('{"mobile_pages": 3123}')
    (tmp_path / "power-progress.json").write_text(json.dumps(power_fixture()))
    for _ in range(2):
        page = render(tmp_path, {})
        assert "3,123 份手機頁" in page and "18,730" in page
        assert "全族判決待齊" in page and "真比較完成" not in page


def test_aggregate_receipt_rejects_partial_or_surplus_results():
    from overview import check_results
    from remote import CONTRASTS

    family = {f"{d}/{c}": 1.0 for d in CONTRASTS for c in CONTRASTS[d]}
    good = dict(family_size=len(family), holm=family, results={"joint/current": {}})
    check_results(good, ["joint"])
    for bad in (
        dict(good, results={}),
        dict(good, holm={}),
        dict(good, family_size=20),
        dict(good, results={"joint/current": {}, "sectional/current": {}}),
    ):
        with pytest.raises(ValueError):
            check_results(bad, ["joint"])


def test_report_reproduces_exact_csv_bytes_without_raw_data(tmp_path, monkeypatch):
    import overview

    power = power_fixture(0)
    (tmp_path / "power.json").write_text(json.dumps(power))
    (tmp_path / "decision.json").write_text(json.dumps(judge.judge(power)))
    monkeypatch.setattr(overview, "render", lambda folder, progress: "summary")
    monkeypatch.setattr(overview, "EVIDENCE_FILES", ("decision.json", "power.json", "monthly.csv"))
    (tmp_path / "dev-bsp.csv").write_text("local only")
    csv_bytes = b"month,count\r\n2026-08,1\r\n"
    (tmp_path / "monthly.csv").write_bytes(csv_bytes)
    for _ in range(2):
        overview.write_report(tmp_path)
        evidence = tmp_path / "report" / "evidence"
        assert (evidence / "monthly.csv").read_bytes() == csv_bytes
        assert not (evidence / "dev-bsp.csv").exists()
    (tmp_path / "monthly.csv").unlink()
    with pytest.raises(FileNotFoundError):
        overview.write_report(tmp_path)
    assert (evidence / "monthly.csv").read_bytes() == csv_bytes


def test_summary_keeps_small_positive_safety_delta_visible():
    from overview import comparisons

    leg = dict(
        rank={"dlogloss": [1.91e-6, -1e-4, 2e-4]},
        market={"paired": {"gap_change": {"dll_per_race": 0, "ci": [-0.01, 0.01]}}},
    )
    result = dict(engine=leg, blend=leg, research_screen_met=False)
    report = comparisons(dict(holm={"race_shape/more_data": 0.3228}, results={"race_shape/more_data": result}))
    assert "+0.00000191" in report
