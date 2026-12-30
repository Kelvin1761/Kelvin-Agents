import numpy as np
import pandas as pd
import pytest

from history import Census, Key
from panel import HistoryIndex
from remote import FEATURES, predict


def test_later_card_and_future_opponent_are_invisible():
    c = Census()
    k = Key("2026-07-27", "ascot", 1, False, "alpha")
    peer = k._replace(horse="beta")
    c.add(k, k.day, {"finish": 2, "starters": 9, "weight": 53})
    c.add(peer, k.day, {"finish": 1, "starters": 9})
    c.add(peer._replace(day="2026-07-29"), "2026-07-31", {"finish": 1})
    c.add(k, "2026-07-31", {"race_l600": 35, "sp": 50, "hc": 70})
    c.add(k._replace(day="2026-07-30", trial=True), "2026-07-30", {"finish": 2, "starters": 4})
    idx = HistoryIndex(c)
    before, _ = idx.features(k._replace(day="2026-07-31"))
    after, _ = idx.features(k._replace(day="2026-08-01"))
    assert before["prior_weight"] == 53 and before["prior_trial_days"] == 1
    assert before["prior_race_l600"] is None and after["prior_race_l600"] == 35
    assert before["prior_opponent_next_rate"] is None and after["prior_opponent_next_rate"] == 1
    assert set(before) == set(FEATURES)
    c.add(k, "2026-08-01", {"finish": 4})
    assert idx.features(k._replace(day="2026-08-02"))[0]["prior_weight"] is None


def synthetic():
    rows = []
    for d in ["2026-07-01", "2026-08-05", "2026-08-06"]:
        for r in range(25):
            for n in range(1, 9):
                rows.append(
                    dict(
                        date=d,
                        race_id=f"{d}|Ascot|{r + 1}",
                        horse_no=n,
                        finish_pos=n,
                        label_from=d,
                        label_until=None,
                        **{k: float(n) for k in FEATURES},
                    )
                )
    return pd.DataFrame(rows)


def test_tree_forward_missing_and_short_training():
    t = synthetic()
    p = predict(t, "track")
    first = p[p.race_id.str.startswith("2026-08-05")]
    assert first.history.notna().all() and first.history.nunique() > 1 and first.recent.isna().all()
    t.loc[t.date == "2026-07-01", "label_from"] = "2026-08-05"
    p = predict(t, "track")
    assert p[p.race_id.str.startswith("2026-08-05")].history.isna().all()
    last = p[p.race_id.str.startswith("2026-08-06")]
    assert last.recent.notna().all()
    t.loc[t.date == "2026-08-06", ["prior_wet_rate", "prior_last_venue_rate"]] = np.nan
    assert predict(t, "track").tail(200).history.isna().all()
    with pytest.raises(ValueError):
        predict(t.assign(sp=4), "track")
    with pytest.raises(ValueError):
        predict(pd.concat([t, t]), "track")


def test_rerank_ties_missing_identity_and_more_data():
    from judge import versions, match

    r = pd.DataFrame(
        dict(
            race_id=["2026-08-05|Ascot|1"] * 4,
            horse_no=[1, 2, 3, 4],
            m_track=[55.0, 60.0, 70.0, 75.0],
            ability=[40.0, 50.0, 60.0, 70.0],
            history=[1.0, 0.0, 0.0, np.nan],
            recent=[0.0, 1.0, np.nan, np.nan],
        )
    )
    a = versions(r, "track", "current")
    assert list(a.right_dim) == [70.0, 57.5, 57.5, 75.0] and list(a.left) == list(r.ability)
    b = versions(r, "track", "more_data")
    assert list(b.left_dim) == [55, 60, 70, 75] and list(b.right_dim) == [60, 55, 70, 75]
    with pytest.raises(ValueError, match="roster"):
        match(r, r.iloc[1:])
    with pytest.raises(ValueError, match="duplicate"):
        match(r, pd.concat([r, r]))


def test_label_superset_requires_exact_frozen_extra_keys():
    from judge import align_labels

    base = pd.DataFrame(dict(race_id=["2026-08-05|Ascot|1"], horse_no=[1]))
    lab = base.assign(finish_pos=1, sp=3)
    extras = pd.DataFrame(
        dict(
            race_id=["2026-10-24|2026-10-24 Gold Coast Race 1-8|1"] * 7,
            horse_no=range(1, 8),
            finish_pos=range(1, 8),
            sp=2.0,
        )
    )
    assert len(align_labels(base, pd.concat([lab, extras]))) == 1
    with pytest.raises(ValueError):
        align_labels(base, pd.concat([lab, extras.iloc[1:]]))


def test_real_guard_and_power_before_file_io(tmp_path):
    from pack import policy_report, prepare, colab_queue
    from judge import judge
    from datetime import date

    t = synthetic()
    policy = policy_report(t)
    assert "prior_weight" in policy["requires_separate_approval"] and policy["early_rows"] == 200
    p = tmp_path / "panel.csv"
    t.to_csv(p, index=False)
    with pytest.raises(ValueError, match="column not allowed"):
        colab_queue.validate_domain_csv(p, "au", date(2026, 11, 23), set())
    t[["date", "race_id"]].to_csv(p, index=False)
    with pytest.raises(ValueError, match="AU race_id"):
        colab_queue.validate_domain_csv(p, "au", date(2026, 11, 23), set())
    t.loc[t.date == "2026-08-05", ["date", "race_id"]].to_csv(p, index=False)
    colab_queue.validate_domain_csv(p, "au", date(2026, 11, 23), set())
    receipt = power_fixture()
    assert judge(receipt)["status"] == "not_opened_power"
    with pytest.raises(ValueError, match="50%"):
        prepare(tmp_path / "absent", tmp_path / "out", receipt)
    t.to_csv(p, index=False)
    with pytest.raises(ValueError, match="column not allowed"):
        r = power_fixture(pass_count=3)
        from remote import GROUPS

        r["by_dimension"] = {
            d: dict(available=200, total=200, historical=200, coverage=0.5, runs=r["runs"]) for d in GROUPS
        }
        from pack import panel_digest

        r["panel_sha256"] = panel_digest(p)
        prepare(p, tmp_path / "out", r)
    assert not (tmp_path / "out").exists()


def power_fixture(pass_count=0):
    from pack import POWER_BASE

    return dict(
        platform="au",
        gap_pp=2,
        coverage=0.5,
        pass_rate=pass_count / 5,
        baseline_sha256=POWER_BASE,
        nnull=50,
        runs=[dict(seed=s, verdict="PASS" if s < pass_count else "REJECT") for s in range(5)],
    )


def test_last_measured_split_and_delayed_capture():
    c = Census()
    older = Key("2026-07-01", "ascot", 2, False, "runner")
    c.add(older, older.day, {"finish": 2})
    c.add(older, "2026-08-02", {"runner_l600": 34.5})
    newer = older._replace(day="2026-07-20")
    c.add(newer, newer.day, {"race_l600": 36.5, "finish": 3})
    ix = HistoryIndex(c)
    assert ix.features(older._replace(day="2026-08-02"))[0]["prior_runner_l600"] is None
    x = ix.features(older._replace(day="2026-08-03"))[0]
    assert x["prior_runner_l600"] == 34.5 and x["prior_race_l600"] == 36.5


def test_prediction_and_label_provenance():
    from remote import validate

    t = synthetic()
    assert predict(t, "track").dimension.eq("track").all()
    t.loc[0, "label_until"] = "2026-06-30"
    with pytest.raises(ValueError, match="label"):
        validate(t)


def test_unverified_currency_and_quality_metadata():
    c = Census()
    k = Key("2026-07-01", "foreigntrack", 1, False, "alpha")
    for date_ in ("2026-07-01", "2026-07-15"):
        c.add(
            k._replace(day=date_),
            date_,
            {
                "finish": 2,
                "starters": 8,
                "prize": 30000,
                "margin": 2,
                "header_margin": True,
                "distance": 1000,
                "race_class": "BM64",
            },
        )
    target = k._replace(day="2026-08-01")
    x, meta = HistoryIndex(c).features(target)
    assert x["prior_purse"] is None and x["prior_quality_raw"] is None
    domestic = k._replace(horse="beta")
    c.add(domestic, k.day, {"finish": 6}, "raw")
    x, meta = HistoryIndex(c).features(target)
    assert x["prior_purse"] == 30000 and meta["quality_trip"] == 1000 and meta["quality_runs"] == 2


def test_sealed_inputs_need_observed_records():
    from sealed import archived_inputs

    h = dict(
        horse_name="Alpha",
        _data={
            "track_stats_line": "同場: 3:1-0-1 | 同程: 2:0-1-0",
            "going_stats_line": "好地: 3:1-0-1 | 軟地: 0:0-0-0 | 重地: 0:0-0-0",
        },
    )
    context = dict(going="Good 4", distance="1000m")
    scores = archived_inputs(h, context)
    assert scores["distance_score"] != 60 and "track_score" in scores
    assert archived_inputs({"_data": {"track_stats_line": "同程: 7:"}}, context) == {}


def test_individual_power_gate_cannot_open_empty_or_underpowered_arm():
    from pack import opened_dimensions
    from remote import GROUPS

    r = power_fixture(3)
    with pytest.raises(ValueError):
        opened_dimensions(r)
    r["by_dimension"] = {d: dict(available=0, total=800, historical=0, coverage=0, runs=[]) for d in GROUPS}
    r["by_dimension"]["track"] = dict(
        available=400, total=800, historical=25, coverage=0.25, runs=power_fixture(3)["runs"]
    )
    r["by_dimension"]["race_shape"] = dict(
        available=600, total=800, historical=3, coverage=0.375, runs=power_fixture(2)["runs"]
    )
    assert opened_dimensions(r) == ["track"]
    r["by_dimension"]["track"]["coverage"] = 0.5
    with pytest.raises(ValueError):
        opened_dimensions(r)


def test_archived_trial_pf_branch_and_equal_score_pairs():
    from sealed import archived_inputs

    horse = dict(_data={"pf_metrics": {"pf_runs": [{"run_kind": "trial", "l600_delta": -0.3}]}})
    ctx = dict(
        field_summary={
            "trial_speed_field_count": 3,
            "trial_speed_field_mean": 0.0,
            "trial_speed_field_stdev": 0.5,
        }
    )
    assert archived_inputs(horse, ctx)["trial_speed_score"] == 72
    from judge import pairs_by_field

    table = pd.DataFrame(
        dict(
            race_id=["a"] * 4 + ["b"] * 2,
            field_size=[4] * 4 + [7] * 2,
            finish_pos=[1, 2, 3, 4, 1, 6],
            left_dim=[60] * 6,
            right_dim=[62, 62, 62, 55, 53, 58],
        )
    )
    d = pairs_by_field(table)
    assert d["complete"]["pairs"] == 3 and d["complete"]["right"] == 1
    assert d["partial"]["left"] == 0.5 and d["partial"]["right"] == 0


def test_real_rulers_on_synthetic_paired_data():
    from judge import compare

    t = synthetic()
    t = t[t.date >= "2026-08-05"].assign(sp=4.0, left=60.0, right=60.0)
    result = compare(t, "left", "right")
    assert result["rank"]["reason"] == "no_scored_races" and not result["pass_chase"]
    assert "paired" in result["market"]


def test_pack_only_proposes_historical_rows_ever_trainable():
    from pack import policy_report

    t = synthetic()
    old = t.date < "2026-08-05"
    t.loc[old, list(FEATURES)] = np.nan
    t.loc[0, "prior_margin"] = 0
    t.loc[1, "prior_margin"] = 2
    t.loc[1, "label_until"] = "2026-07-31"
    d = policy_report(t)
    assert d["early_rows"] == 1 and d["local_historical_rows"] == 200


def test_market_values_and_future_labels_cannot_change_forecasts():
    k = Key("2026-07-01", "ascot", 1, False, "alpha")

    def inputs(price):
        c = Census()
        c.add(k, k.day, {"finish": 2, "starters": 7, "sp": price, "last_fluc": price + 1}, "raw")
        return HistoryIndex(c).features(k._replace(day="2026-08-05"))[0]

    assert inputs(2) == inputs(200)
    t = synthetic()
    original = predict(t, "stability")
    t.loc[t.date == "2026-08-06", "finish_pos"] = 1
    pd.testing.assert_frame_equal(predict(t, "stability"), original)


def test_target_venue_from_result_cannot_supply_today_context():
    k = Key("2026-07-01", "ascot", 1, False, "alpha")
    c = Census()
    c.add(k, k.day, {"finish": 1}, "raw")
    ix = HistoryIndex(c)
    future = k._replace(day="2026-08-05")
    same = ix.features(future)[0]
    moved = ix.features(future._replace(venue="belmont"))[0]
    assert same == moved


def test_rebuild_requires_roster_and_applies_trip_adjustment():
    from parity import field_recon
    from au_racing_engine import stability

    f = pd.DataFrame(
        dict(
            prior_quality_raw=[-0.2, 0, 0.2],
            quality_runs=[3] * 3,
            quality_trip=[1000] * 3,
            overseas_proxy=False,
            distance_m=1800,
            barrier=[1, 2, 3],
            historical_roster=True,
            distance=1800,
            venue="belmont",
        )
    )
    out = field_recon(f)
    assert out.historical_pace_map_score.eq(60).all()
    assert out.historical_form_quality_score.iloc[1] == 60 + stability.trip_change(1800, 1000)[0]
    f.loc[1, "barrier"] = 1
    assert field_recon(f).historical_pace_map_score.isna().all()
    f.loc[1, "overseas_proxy"] = True
    assert pd.isna(field_recon(f).historical_form_quality_score.iloc[1])


def test_end_to_end_two_bases_and_display_ruler_on_synthetic_scored_days():
    from judge import compare_contrast, blend_receipt
    from remote import KEY, START, END
    from history import CLEAN_SINCE, END as OFFICIAL_END

    assert (START, END) == (CLEAN_SINCE, OFFICIAL_END)
    days = list(pd.date_range(START, periods=28).strftime("%Y-%m-%d"))
    records = []
    for i, day in enumerate(days):
        for n in range(1, 9):
            records.append(
                dict(
                    date=day,
                    race_id=f"{day}|Ascot|1",
                    horse_no=n,
                    field_size=8,
                    sp=5 + n / 5,
                    finish_pos=1 + (n + i) % 8,
                    ability=59 + n / 3,
                    f_distance_score=55.0 + n,
                    history=(9 - n) / 10,
                    recent=n / 10,
                )
            )
    rows = pd.DataFrame(records)
    expected = days[3:]
    mix = rows[rows.date.isin(expected)][KEY].assign(p_win=0.125)
    params = blend_receipt.frozen()
    params["clip"] = blend_receipt.CLIP
    result, p = compare_contrast(rows, "distance", "more_data", expected, mix, params)
    assert result["engine"]["rank"]["days"] == 8 and result["blend"]["rank"]["days"] == 5
    assert result["display_only"]["races"] == 8
    assert result["within_field"]["complete"]["pairs"] == 28 * 3 * 5
    assert not result["guards_met"] and 0 <= p <= 1


def test_remote_script_normal_cli_reads_multiple_parts(tmp_path):
    from pathlib import Path
    import subprocess
    import sys

    table = synthetic()
    parts = [tmp_path / "a.csv", tmp_path / "b.csv"]
    for part, sub in zip(parts, (table.iloc[:299], table.iloc[299:])):
        sub.to_csv(part, index=False)
    out = tmp_path / "p.csv"
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("remote.py")),
            "-f",
            "kernel.json",
            "--input",
            *map(str, parts),
            "--dimension",
            "track",
            "--out",
            str(out),
        ],
        check=True,
    )
    pd.testing.assert_frame_equal(pd.read_csv(out), predict(table, "track"))


def test_colab_bundle_executes_offline_on_synthetic_files(tmp_path):
    from pack import bundled_runner

    t = synthetic()
    path = tmp_path / "one.csv"
    dest = tmp_path / "out.csv"
    t.to_csv(path, index=False)
    code = bundled_runner("preparation", [str(path)], str(dest))
    exec(compile(code, "synthetic_colab.py", "exec"), {"__name__": "__main__"})
    pd.testing.assert_frame_equal(pd.read_csv(dest), predict(t, "preparation"))


def test_parity_separates_neutral_agreement_from_real_variation():
    from parity import stats

    result = stats(pd.Series([60.0, 60.0, 63.0, np.nan]), pd.Series([60.0, 61.0, 63.002, 65.0]), 0.005)
    assert result["compared"] == 3 and result["within_tolerance"] == 2
    assert result["both_neutral"] == 1 and result["nonneutral_within_tolerance"] == 1


def test_dated_formguide_only_sensitivity_is_conservative():
    from cohorts import dated_form_evidence

    f = pd.DataFrame(
        [
            ("a", "2026-07-01", "r1", 1, '{"finish":"2026-07-08"}'),
            ("a", "2026-07-08", "same", 2, '{"finish":"2026-07-15"}'),
            ("a", "2026-07-09", "valid", 3, '{"finish":"2026-08-01"}'),
            ("a", "2026-07-16", "late", 4, '{"finish":"2026-08-05"}'),
            ("b", "2026-07-01", "raw", 1, '{"finish":"2026-07-01"}'),
            ("b", "2026-07-20", "unproven", 3, '{"finish":"2026-07-30"}'),
        ],
        columns=["horse", "day", "race_id", "finish", "first_seen_by_field"],
    )
    assert dated_form_evidence(f)["2026-08-05"] == {"races": 1, "runners": 1}
    assert dated_form_evidence(f)["2026-11-23"] == {"races": 2, "runners": 2}
