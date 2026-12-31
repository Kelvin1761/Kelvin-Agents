from pathlib import Path
import sys

import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipoff_20270101 import build as B


@pytest.mark.parametrize(
    "text,kind",
    [
        (None, "unknown"),
        ("   ", "unknown"),
        ("HEALTH & SAFETY PROTOCOLS", "inactive"),
        ("", "unknown"),
        ("COACH'S DECISION", "coach"),
        ("DNP-CD", "coach"),
        ("DNP - Coach’s Decision (knee)", "coach"),
        ("DNP - OTHER", "inactive"),
        ("GAME TIME DECISION", "inactive"),
        ("WARM UP", "inactive"),
        ("NOT INJURED", "inactive"),
        ("INACTIVE", "inactive"),
        ("SPRAINED LEFT ANKLE", "inactive"),
        ("ILLNESS", "inactive"),
        ("REST", "inactive"),
        ("SUSPENDED BY LEAGUE", "inactive"),
        ("DID NOT DRESS", "inactive"),
    ],
)
def test_reason(text, kind):
    assert B.reason_kind(text) == kind


def test_old_simulator_changes_with_participation():
    draw = B.absence.draw_status
    assert draw(401000000, 3, False, False) != draw(401000000, 3, True, False)


def test_dev_boundary():
    assert B.opp.us_day_ok("2026-11-29")
    for d in ("2026-10-28", "2026-10-29", "2026-10-31", "2026-11-03", "2026-11-30", "2026-12-01"):
        assert not B.opp.us_day_ok(d)


from nba_tipoff_20270101 import judge as J, pack as P, run_colab as R
from nba_absence_share_20261231 import judge_sealed_ref as ref
import csv
import json
import numpy as np


def sample():
    raw, base = [], []
    for i in range(1, 8):
        d = f"2025-01-{i:02}"
        for team in (1, 2):
            for n in range(1, 11):
                a = team * 10 + n
                # On day 6, a regular is declared out and a bench player starts.
                injured = team == 1 and i == 6 and n == 5
                coach = n == 8
                start = n <= 5 if i != 6 or team == 2 else n in (1, 2, 3, 4, 6)
                st = {k: float(n) for k, v in B.absence.REN.items() if v in B.absence.BOX}
                st.update(minutes=0 if injured or coach else 24, points=0 if injured or coach else n * 2)
                raw.append(
                    dict(
                        game_id=100 + i,
                        game_date=d,
                        team_id=team,
                        opponent_team_id=3 - team,
                        season_type=2,
                        team_abbreviation=("BOS", "IND")[team - 1],
                        athlete_id=a,
                        game_date_time=pd.Timestamp(d + " 19:00", tz="America/New_York"),
                        athlete_display_name=f"Player {a}",
                        athlete_position_abbreviation="C" if n in (5, 6) else "G",
                        starter=start,
                        did_not_play=injured or coach,
                        reason="REST" if injured else ("DNP-CD" if coach else None),
                        **st,
                    )
                )
                if i >= 4 and n in (1, 6):
                    base.append(
                        dict(
                            game_id=100 + i,
                            date=d,
                            team_id=team,
                            player_id=a,
                            z_usage_posc=int(n == 6),
                            z_usage_posg=int(n == 1),
                            z_minutes_start5=float(n == 1),
                        )
                    )
    return pd.DataFrame(raw), pd.DataFrame(base)


@pytest.mark.parametrize("reports", [{}, {"2025-01-06": {"BOS": {"player15": "Out"}, "IND": {"player25": "DTD"}}}])
def test_current_outcomes_and_coach_dnp_invariant(reports):
    raw, base = sample()

    def features(r):
        f, _ = B.make_features(r, base, reports, 2025)
        return f[f.date <= "2025-01-06"].reset_index(drop=True)

    original = features(raw)
    changed = raw.copy()
    today = changed.game_date == "2025-01-06"
    changed.loc[today, "minutes"] = np.arange(today.sum()) % 2 * 50
    changed.loc[today, "points"] = np.arange(today.sum()) * 4
    cd = today & changed.reason.eq("DNP-CD")
    changed.loc[cd, ["reason", "athlete_display_name", "athlete_position_abbreviation"]] = [
        "DNP - Coach’s Decision (different details)",
        "Edited",
        "F",
    ]
    pd.testing.assert_frame_equal(original, features(changed))
    pd.testing.assert_frame_equal(original, features(raw.sample(frac=1, random_state=3)))
    f = original.query("date == '2025-01-06' and player_id == 16").iloc[0]
    assert f[B.S].tolist() == [1, 1, 1, 4, 1]
    assert f[B.A[0]] == 1 and f[B.A[1]] == 24
    assert f[B.REPORT] == bool(reports)
    changed = raw.copy()
    changed.loc[today & (changed.athlete_id == 15), "reason"] = "COACH'S DECISION"
    f2 = features(changed)
    assert f2.query("date == '2025-01-06' and player_id == 16").iloc[0][B.A[0]] == 0
    assert "z_usage_inactive_vac_load" in B.A


def test_absence_all_25_match_original_weighted_formula(monkeypatch):
    raw, base = sample()
    hist = B.absence.Builder()
    d = raw[raw.game_date < "2025-01-06"].rename(columns=B.absence.REN)
    d = d[d.MIN > 0].assign(
        season=2025,
        date=lambda x: x.game_date,
        pos=lambda x: x.athlete_position_abbreviation,
        LOAD=lambda x: x.FGA + 0.44 * x.FTA + x.TOV,
    )
    for _, g in d.groupby("date"):
        hist.add_day(g.to_dict("records"))
    reg, total = hist.regulars(1, 2025, 16)
    last = {11, 12, 13, 14, 15}
    gone = {12, 15}
    monkeypatch.setattr(
        B.absence, "P_OUT", {(old, s): float(s == "Out") for old in (True, False) for s in ("Out", "none")}
    )
    observed = {a: reg[a] for a in gone}
    expected = hist.listed(observed, total, last, {a: "Out" for a in observed}, "C")
    got = B.inactive_shares(hist, reg, total, last, gone, "C")
    assert [got[c] for c in B.A] == pytest.approx([expected[c] for c in B.L])


def test_bad_or_missing_declarations():
    raw, base = sample()
    today = raw.game_date.eq("2025-01-06") & raw.team_id.eq(1)
    raw.loc[today & raw.athlete_id.eq(16), "starter"] = False
    f, _ = B.make_features(raw, base, {}, 2025)
    assert f.query("date == '2025-01-06' and player_id==16").iloc[0][B.S].tolist() == [-1, -2, -2, -1, -1]
    raw.loc[today & raw.athlete_id.eq(15), "starter"] = True
    f, audit = B.make_features(raw, base, {}, 2025)  # 矛盾聲明：整隊當未知
    row = f.query("date == '2025-01-06' and player_id==16").iloc[0]
    assert not row[B.A].any() and row[B.S].tolist() == [-1, -2, -2, -1, -1]
    assert audit["contradictory_team_games"] == 1


def test_anonymous_and_duplicate_records():
    raw, base = sample()
    raw.loc[raw.athlete_id.eq(18), "athlete_id"] = np.nan
    f, audit = B.make_features(raw, base, {}, 2025)
    assert audit["anonymous_rows"] == 7 and len(f) == len(base)
    _, ok = B.make_features(pd.concat([raw, raw.iloc[[0]]]), base, {}, 2025)
    assert ok == audit
    with pytest.raises(ValueError, match="duplicate"):
        B.make_features(pd.concat([raw, raw.iloc[[0]].assign(starter=False)]), base, {}, 2025)
    with pytest.raises(ValueError, match="missing frozen"):
        B.make_features(raw, base.assign(game_id=99999), {}, 2025)


def test_official_reports_slots_names_and_conflicts(tmp_path):
    d = "2025-01-06"
    row = dict(game_date="01/06/2025", team="SA", key="test", status="probable")
    report = dict(date=d, slot="05AM", n=1, err=None, noteam=0, rows=[row])
    path = tmp_path / "official.jsonl"
    path.write_text("\n".join(map(json.dumps, [report, dict(report, slot="05PM", rows=[dict(row, status="out")])])))
    assert B.early_reports(path, {d})[d]["SAS"] == {"test": "DTD"}
    path.write_text(json.dumps(dict(report, rows=[row, dict(row, status="out")])))
    with pytest.raises(ValueError, match="conflicting"):
        B.early_reports(path, {d})
    for ts, ok in [("05:30", True), ("05:29", False), ("19:00", True)]:
        assert B.early_enough(d, pd.Timestamp(f"{d} {ts}", tz="America/New_York")) is ok
    assert not B.early_enough(d, pd.Timestamp(d))
    path.write_text(json.dumps(dict(report, noteam=1)))
    assert not B.early_reports(path, {d})[d]


def test_five_shares_across_transfers_and_missing_history():
    vals = B.starter_features(6, {1, 2, 3, 4, 6}, {1, 2, 3, 4, 5}, {}, {}, 0)
    assert vals == [1, 1, -2, -1, -1]
    raw, base = sample()
    # Player 15 played elsewhere the previous day. Team 1 cannot count the old player as a vacancy.
    raw.loc[
        raw.athlete_id.eq(15) & raw.game_date.eq("2025-01-05"),
        ["team_id", "opponent_team_id", "team_abbreviation", "starter"],
    ] = [2, 1, "IND", False]
    f, _ = B.make_features(raw, base, {}, 2025)
    assert f.query("date=='2025-01-06' and player_id==16").iloc[0][B.A[0]] == 0


def fixture_predictions(tmp_path, direction=-1):
    rows = []
    for t in ref.EXPECT:
        for i in (1, 2):
            for s in ref.STATS:
                r = dict(
                    date=f"{t}-01-0{i}",
                    season=t,
                    game_id=t * 10 + i,
                    player_id=i,
                    MIN=24,
                    stat=s,
                    y=3,
                    l0=1,
                    l1=2,
                    l2=3,
                    promoted=i == 1,
                    benched=i == 2,
                    absent=0,
                )
                r.update(promoted=int(r["promoted"]), benched=int(r["benched"]))
                for arm in J.ARMS:
                    for j in range(3):
                        r[f"p{j}_{arm}"] = 0.5 if arm == "L" else 0.5 - direction * 0.1
                    r["mu_" + arm], r["em_" + arm], r["nll_" + arm] = 3.0, 24.0, 1.0
                rows.append(r)
    path = tmp_path / "pred.csv.gz"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path, rows


@pytest.mark.parametrize("shift,want", [(-1, "PASS"), (0, "UNRESOLVED"), (1, "WORSE")])
def test_judge_three_verdicts(tmp_path, monkeypatch, capsys, shift, want):
    path, _ = fixture_predictions(tmp_path, shift)
    monkeypatch.setattr(ref, "EXPECT", {t: 2 for t in ref.EXPECT})
    hashes = {
        str(t): J.record_digest(
            [(t * 10 + i, i, f"{t}-01-0{i}", "24|3|3|3|3", int(i == 1), int(i == 2), 0) for i in (1, 2)]
        )
        for t in ref.EXPECT
    }
    spec = dict(tests=list(ref.EXPECT), keys=hashes)
    acc = J.read(path, spec)
    assert set(J.evaluate(acc).values()) == {want}
    verdict = capsys.readouterr().out.splitlines()[-1]
    assert "賽後 box 還原" in verdict and "約一成" in verdict
    spec["keys"][str(next(iter(ref.EXPECT)))] = "altered"
    with pytest.raises(ValueError, match="identities"):
        J.read(path, spec)


@pytest.mark.parametrize("change", ["duplicate", "missing", "bad_flag", "wrong_date", "missing_arm", "invalid_p"])
def test_judge_rejects_inconsistent_outputs(tmp_path, change):
    path, rows = fixture_predictions(tmp_path)
    pred = pd.DataFrame(rows)
    if change == "duplicate":
        pred = pd.concat([pred, pred.iloc[:1]])
    if change == "missing":
        pred = pred.iloc[1:]
    if change == "bad_flag":
        pred.loc[1, "promoted"] = 0
    if change == "wrong_date":
        pred.loc[0, "date"] = "2026-12-01"
    if change == "missing_arm":
        pred = pred.drop(columns="p0_AS")
    if change == "invalid_p":
        pred.loc[0, "p0_A"] = 1.5
    pred.to_csv(path, index=False)
    with pytest.raises((ValueError, SystemExit)):
        J.read(path, dict(tests=list(ref.EXPECT)), True)


def test_folds_and_holm():
    dates = pd.DataFrame(dict(date=["2020-01-01", "2021-01-01", "2022-01-01"]))
    tr, va, te = R.indices(dates, np.array([2020, 2021, 2022]), 2022, False)
    assert [v.tolist() for v in (tr, va, te)] == [[0], [1], [2]]
    assert ref.holm({"AS": 0.02, "A": 0.06, "S": 0.009}) == pytest.approx({"S": 0.027, "AS": 0.04, "A": 0.06})
    assert ref.classify(dict(lo=-0.1, hi=-0.01), dict(a=-1, b=-1, c=-1, d=1, e=1), {}, 0.01) == "UNRESOLVED"
    assert (
        ref.classify(dict(lo=-0.1, hi=-0.01), dict(a=-1, b=-1, c=-1, d=-1), {"REB": dict(lo=-0.01, d=0.00051)}, 0.01)
        == "UNRESOLVED"
    )


def test_control_never_sees_tip_list_and_role_does_not_change_a():
    raw, base = sample()
    orig, _ = B.make_features(raw, base, {}, 2025)
    day = "2025-01-06"
    raw.loc[raw.game_date.eq(day) & raw.athlete_id.eq(15), "reason"] = None
    changed, _ = B.make_features(raw, base, {}, 2025)
    pd.testing.assert_frame_equal(orig.loc[orig.date == day, B.L + B.S], changed.loc[changed.date == day, B.L + B.S])
    raw.loc[raw.game_date.eq(day) & raw.athlete_id.isin([16, 17]), "starter"] ^= True
    roles, _ = B.make_features(raw, base, {}, 2025)
    pd.testing.assert_frame_equal(
        changed.loc[changed.date == day, B.L + B.A], roles.loc[roles.date == day, B.L + B.A]
    )


def test_l25_uses_live_formula_and_excludes_self():
    from nba_new_base_features import AbsenceHistory

    raw, base = sample()
    reports = {"2025-01-06": {"BOS": {"player15": "Out", "player16": "DTD"}}}
    got, _ = B.make_features(raw, base, reports, 2025)
    past = raw[(raw.game_date < "2025-01-06") & (raw.minutes > 0)].rename(columns=B.absence.REN)
    past = past.assign(date=past.game_date, season=2025, pos=past.athlete_position_abbreviation)
    live = AbsenceHistory()
    for _, g in past.groupby("date"):
        live.add_day(g.to_dict("records"))
    for pid, pos in ((11, "G"), (16, "C")):
        want = live.features(1, 2025, pid, pos, {15: "Out", 16: "DTD"})
        row = got[(got.date == "2025-01-06") & (got.player_id == pid)].iloc[0]
        assert row[B.REPORT] == 1
        assert [row[c] for c in B.L] == [want[c] for c in B.L]


def test_rules_for_the_real_domain_guard(tmp_path):
    import colab_queue as queue
    from datetime import date

    cutoff = queue.domain_dev_end("nba")
    import dev_inventory

    hold = {date.fromisoformat(d) for d in dev_inventory.NBA_HOLDOUT_DAYS}
    headers = ["date", "game_id", *B.A, *B.L, *B.S]
    path = tmp_path / "probe.csv"

    def write(cols, day):
        with path.open("w") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerow([day, 100] + [0] * (len(cols) - 2))

    write(headers, "2026-11-29")
    queue.validate_domain_csv(path, "nba", cutoff, hold)
    for cols, day in [
        (headers + ["z_usage_odds"], "2026-01-01"),
        (headers, "2026-11-03"),
        (headers, "2026-12-01"),
    ]:
        write(cols, day)
        with pytest.raises(ValueError):
            queue.validate_domain_csv(path, "nba", cutoff, hold)


def test_precheck_and_failed_pack(tmp_path):
    from nba_tipoff_20270101 import power

    with pytest.raises(ValueError, match="precheck"):
        P.pack(tmp_path, tmp_path / "work")
    d = dict(
        exp="EXP-20270101-01",
        previous=power.PREVIOUS,
        family=3,
        effect=power.EFFECT,
        dev_rows=4 * sum(ref.EXPECT.values()),
        se_proxy=0.00005,
        power=power.sensitivity(0.00005),
    )
    path = tmp_path / "power.json"
    path.write_text(json.dumps(d))
    P.check_power(path)
    d.update(se_proxy=0.001, power=power.sensitivity(0.001))
    path.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="50%"):
        P.check_power(path)
    path = tmp_path / "tip.2025.csv.gz"
    path.write_bytes(b"partial")
    (tmp_path / "audit.2025.json").write_text(
        json.dumps(dict(year=2025, availability_rule=B.AVAILABILITY_RULE, table_sha256="wrong"))
    )
    with pytest.raises(ValueError, match="audit"):
        P.pack(tmp_path, tmp_path / "smoke", True)
    assert not (tmp_path / "smoke").exists()


def test_non_dev_box_file_rejected_before_open(tmp_path):
    with pytest.raises(ValueError, match="completed"):
        B.read_box(tmp_path, 2027)


def test_last_hour_cutoff_and_blank_reports(tmp_path):
    report = dict(date="2025-01-06", slot="05AM", err=None, n=7, noteam=0, rows=[])
    path = tmp_path / "parsed.jsonl"
    path.write_text(json.dumps(report))
    assert not B.early_reports(path, {"2025-01-06"})["2025-01-06"]
    raw, base = sample()
    raw = raw.assign(game_date="2026-12-01")
    with pytest.raises(ValueError, match="non-dev"):
        B.make_features(raw, base, {}, 2026)


def test_unknown_regular_is_not_a_confirmed_return():
    raw, base = sample()
    prior = raw.game_date.eq("2025-01-05") & raw.athlete_id.eq(15)
    now = raw.game_date.eq("2025-01-06") & raw.athlete_id.eq(15)
    raw.loc[prior, ["minutes", "did_not_play", "starter", "reason"]] = [0, True, False, "REST"]
    raw.loc[now, "reason"] = ""
    f, _ = B.make_features(raw, base, {}, 2025)
    r = f[(f.date == "2025-01-06") & (f.player_id == 16)].iloc[0]
    assert r["z_minutes_inactive_delta"] == 0
    assert r[B.A[0]] == 0


def test_missing_regular_counts_in_a_regardless_of_early_report():
    raw, base = sample()
    day = "2025-01-06"
    teammate = raw.athlete_id.eq(15)
    raw = raw[~(teammate & raw.game_date.isin(["2025-01-05", day]))]
    targets = base[base.date.eq(day)]
    key = B.availability_name_key("Player 15")

    def build(status):
        return B.make_features(raw, targets, {day: {"BOS": {key: status}}}, 2025)

    listed, audit = build("Out")
    unlisted, other = build("none")
    assert audit["regular_absent_from_box"] == audit["missing_previous_absence"] == 1
    assert audit["missing_early_out"] == 1 and other["missing_early_out"] == 0
    pd.testing.assert_frame_equal(listed[B.A], unlisted[B.A])
    row = listed.player_id.eq(16)
    assert listed.loc[row, B.A[1]].item() == 24
    p = B.absence.P_OUT
    assert (listed.loc[row, B.L[1]] - unlisted.loc[row, B.L[1]]).item() == pytest.approx(
        24 * (p[True, "Out"] - p[True, "none"])
    )
    _, fallback = B.make_features(raw, targets, {}, 2025)
    assert fallback["missing_early_out"] == 0


def test_pack_retries_have_the_same_inputs_and_formal_paths_resolve(tmp_path, monkeypatch):
    import hashlib
    from nba_tipoff_20270101 import power

    cols = ["z_usage_posg", "z_usage_posc", "z_minutes_start1", "z_minutes_start5"]
    cols += [f"z_rate_fixture_{i}" for i in range(98)]
    header = [*B.KEY, *cols]
    monkeypatch.setattr(B, "BASE_HEADER", hashlib.sha256(",".join(header).encode()).hexdigest())
    monkeypatch.setattr(P, "YEARS", (2025, 2026))
    monkeypatch.setattr(P, "TESTS", (2025, 2026))
    monkeypatch.setattr(ref, "EXPECT", {2025: 1, 2026: 1})
    for year in P.YEARS:
        keys = dict(game_id=year, date=f"{year}-03-03", player_id=123, team_id=5)
        f = pd.DataFrame(
            [
                dict(
                    keys,
                    **dict.fromkeys([*cols, *B.L, *B.A, *B.S, B.REPORT], 0),
                    stat="MIN|PTS|REB|AST|FG3M",
                    y="21|3|2|1|0",
                )
            ]
        )
        table = tmp_path / f"tip.{year}.csv.gz"
        f.to_csv(table, index=False)
        (tmp_path / f"audit.{year}.json").write_text(
            json.dumps(
                dict(
                    year=year,
                    availability_rule=B.AVAILABILITY_RULE,
                    table_sha256=hashlib.sha256(table.read_bytes()).hexdigest(),
                )
            )
        )
    precheck = tmp_path / "power.json"
    precheck.write_text(
        json.dumps(
            dict(
                exp="EXP-20270101-01",
                previous=power.PREVIOUS,
                effect=power.EFFECT,
                family=3,
                dev_rows=8,
                se_proxy=0.00005,
                power=power.sensitivity(0.00005),
            )
        )
    )
    pack = tmp_path / "formal"
    spec = P.pack(tmp_path, pack, power_file=precheck)
    job = json.loads((pack / "job.json").read_text())
    assert Path(job["script"]).is_file() and all(Path(p).is_file() for p in job["input"])
    assert spec["availability_rule"] == B.AVAILABILITY_RULE
    assert spec["columns"] == {"L": cols + B.L, "A": cols + B.A, "S": cols + B.L + B.S, "AS": cols + B.A + B.S}
    assert B.REPORT not in spec["header"]
    assert P.pack(tmp_path, tmp_path / "retry", power_file=precheck)["files"] == spec["files"]
    with pytest.raises(FileExistsError):
        P.pack(tmp_path, pack, power_file=precheck)

    # A guard failure must never publish a partial directory.
    def reject(*args, **kwargs):
        raise ValueError("guard rejected")

    monkeypatch.setattr(P.colab_queue, "validate_job", reject)
    with pytest.raises(ValueError, match="guard rejected"):
        P.pack(tmp_path, tmp_path / "rejected", power_file=precheck)
    assert not (tmp_path / "rejected").exists()
    audit_file = tmp_path / "audit.2025.json"
    audit = json.loads(audit_file.read_text())
    del audit["availability_rule"]
    audit_file.write_text(json.dumps(audit))
    with pytest.raises(ValueError, match="stale availability"):
        P.pack(tmp_path, tmp_path / "stale", power_file=precheck)


def test_ambiguous_outcomes_change_audit_only():
    raw, base = sample()
    target = (raw.game_date == "2025-01-06") & (raw.athlete_id == 15)
    ok, good = B.make_features(raw, base, {}, 2025)
    assert not good["inactive_outcome_conflicts"]
    raw.loc[target, ["minutes", "points"]] = [15, 3]
    got, bad = B.make_features(raw, base, {}, 2025)
    assert bad["inactive_outcome_conflicts"] == 1
    pd.testing.assert_frame_equal(ok[ok.date == "2025-01-06"], got[got.date == "2025-01-06"])


def test_sealed_judge_entrypoint_and_mixed_attempt(tmp_path, monkeypatch, capsys):
    import hashlib
    import runpy
    import shutil

    sealed = tmp_path / "sealed" / "judge.py"
    sealed.parent.mkdir()
    shutil.copyfile(HERE / "judge.py", sealed)
    path, rows = fixture_predictions(tmp_path)
    pd.DataFrame([r for r in rows if r["season"] == 2026]).to_csv(path, index=False)
    manifest = tmp_path / "manifest.json"
    spec = dict(files={"nba.0.csv.gz": "sample"}, tests=[2026], smoke=True)
    manifest.write_text(json.dumps(spec))
    summary = dict(
        files={"nba.0.csv.gz": "sample"},
        exp="EXP-20270101-01",
        arms=list(J.ARMS),
        smoke=True,
        tests=[2026],
        rows=8,
        pred_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    (tmp_path / "summary.json").write_text(json.dumps(summary))
    monkeypatch.setenv("WC_REPO_ROOT", str(B.REPO))
    monkeypatch.setattr(sys, "argv", [str(sealed), str(tmp_path), str(manifest), "--smoke"])
    with pytest.raises(ValueError, match="availability"):
        runpy.run_path(str(sealed), run_name="__main__")
    manifest.write_text(json.dumps(dict(spec, availability_rule=B.AVAILABILITY_RULE)))
    runpy.run_path(str(sealed), run_name="__main__")
    assert "試行 8 項" in capsys.readouterr().out
    (tmp_path / "summary.json").write_text(json.dumps(dict(summary, pred_sha256="wrong")))
    with pytest.raises(ValueError, match="mismatched"):
        runpy.run_path(str(sealed), run_name="__main__")
    monkeypatch.setattr(sys, "argv", [str(sealed), str(tmp_path), str(manifest)])
    with pytest.raises(ValueError, match="wrong job"):
        runpy.run_path(str(sealed), run_name="__main__")


def test_nine_active_needed_to_count_absences():
    raw, base = sample()
    day = "2025-01-06"
    today = raw.game_date.eq(day) & raw.team_id.eq(1)
    # Both a declared absence and a missing regular in an otherwise complete 9-active box.
    cd = raw.loc[today & raw.athlete_id.eq(18)].assign(athlete_id=99)
    complete = pd.concat([raw[~(today & raw.athlete_id.eq(17))], cd], ignore_index=True)
    targets = base[base.date.eq(day)]

    def build(r):
        f, audit = B.make_features(r, targets, {}, 2025)
        return f[f.player_id.eq(16)].iloc[0], audit

    row, good = build(complete)
    assert row[B.A[0]] == 2 and good["low_active_team_games"] == 0
    # Restoring the missing regular's CD identity makes them active at either
    # bench minute total. Deleting that identified row at ten leaves nine.
    regular_cd = raw.loc[today & raw.athlete_id.eq(17)].assign(
        did_not_play=True, reason="DNP-CD", minutes=0, points=0
    )
    intact = pd.concat([complete, regular_cd], ignore_index=True)
    assert build(intact)[0][B.A[0]] == 1
    # Deleting one CD (or losing its identity) lowers the active count from 9 to 8.
    short = complete[complete.athlete_id.ne(99)]
    row, audit = build(short)
    assert not row[B.A].any()
    assert audit["low_active_team_games"] == audit["low_active_games"] == 1
    row2, audit2 = build(short.sample(frac=1, random_state=22))
    pd.testing.assert_series_equal(row, row2)
    assert audit == audit2
    anon = complete.copy()
    anon.loc[anon.athlete_id.eq(99), "athlete_id"] = np.nan
    assert not build(anon)[0][B.A].any()
    # With nine *identified* active players, an extra anonymous identity still
    # makes missing regulars ambiguous. Keep only the explicit REST absence.
    anon = pd.concat([complete, cd.assign(athlete_id=np.nan)], ignore_index=True)
    assert build(anon)[0][B.A[0]] == 1


@pytest.mark.parametrize(
    "tip,other_game,want", [("18:30", True, 0), ("18:31", True, 1), ("20:00", True, 1), ("19:00", False, 0)]
)
def test_transfer_only_from_roster_known_at_cutoff(tip, other_game, want):
    raw, base = sample()
    day = "2025-01-06"
    move = raw.athlete_id.eq(15) & raw.game_date.eq(day)
    new = raw.loc[move].assign(
        team_id=2,
        team_abbreviation="IND",
        opponent_team_id=1,
        game_id=999 if other_game else 106,
        minutes=0,
        points=0,
        did_not_play=True,
        reason="DNP-CD",
        game_date_time=pd.Timestamp(day + " " + tip, tz="America/New_York"),
    )
    raw = pd.concat([raw[~move], new], ignore_index=True)
    target = base[base.date.eq(day) & base.player_id.eq(16)]
    f, _ = B.make_features(raw, target, {}, 2025)
    assert f[B.A[0]].item() == want
    before, _ = B.make_features(raw[raw.game_date.le(day)], target, {}, 2025)
    pd.testing.assert_frame_equal(before, f)


@pytest.mark.parametrize("missing", [True, False])
def test_prior_dnp_for_new_team_rules_out_old_team_vacancy(missing):
    raw, base = sample()
    pid = raw.athlete_id.eq(15)
    day = "2025-01-06"
    raw.loc[
        pid & raw.game_date.eq("2025-01-05"),
        [
            "team_id",
            "opponent_team_id",
            "team_abbreviation",
            "starter",
            "did_not_play",
            "reason",
            "minutes",
            "points",
        ],
    ] = [2, 1, "IND", False, True, "DNP-CD", 0, 0]
    if missing:
        raw = raw[~(pid & raw.game_date.eq(day))]
    f, audit = B.make_features(raw, base[base.date.eq(day)], {}, 2025)
    assert audit["missing_known_elsewhere"] == int(missing)
    assert not f.loc[f.player_id.eq(16), B.A].to_numpy().any()


def test_inconsistent_opponent_tip_cannot_supply_transfer_evidence():
    raw, base = sample()
    raw.loc[raw.team_id.eq(2), "game_date_time"] += pd.Timedelta(hours=2)
    with pytest.raises(ValueError, match="scheduled tip"):
        B.make_features(raw, base, {}, 2025)


def test_contradictory_declaration_makes_team_unknown():
    g = pd.DataFrame(
        dict(
            athlete_id=range(10),
            starter=[True] * 5 + [False] * 5,
            did_not_play=[True] + [False] * 9,
            kind=["inactive"] + [None] * 9,
        )
    )
    assert B.lineup(g) == (None, None)
    g.loc[0, "did_not_play"] = False
    assert B.lineup(g) == (set(range(5)), set())
