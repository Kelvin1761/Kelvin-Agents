import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_tipmoney_20270101 import market as M


def quote(t, **kw):
    return dict(
        dict(
            row_type="price_obs",
            price_source="ou_two_way",
            capture_source="extraction_time",
            side="over",
            game_tag="SAS_PHX",
            target_date="2026-11-10",
            player="Test Player",
            market="pts",
            line=11,
            ou_line=10.5,
            tip_off="2026-11-10T12:00:00+11:00",
            captured_at=t,
            recorded_at=t,
            post_tip=False,
            late_write=False,
            tip_unknown=False,
            price=1.91,
            complement_price=1.88,
        ),
        **kw,
    )


def test_price_lock_boundary_retry_and_missing():
    rows = [
        quote("2026-11-10T09:09:59+11:00"),
        quote("2026-11-10T09:10:00+11:00"),
        quote("2026-11-10T09:20:00+11:00", price=1.99),
        quote("2026-11-10T12:00:00+11:00"),
        quote("2026-11-10T08:55:00+11:00", ou_line=12.5),
    ]
    got, counts = M.lock_day("2026-11-10", rows)
    assert len(got) == 1 and got[0]["over"] == 1.91 and got[0]["line"] == 10.5
    assert counts["no_post_report_quote"] == 1
    assert M.lock_day("2026-11-10", rows[::-1] + [rows[1]])[0] == got


def test_same_capture_conflict():
    q = quote("2026-11-10T09:10:00+11:00")
    with pytest.raises(ValueError, match="conflicting"):
        M.lock_day("2026-11-10", [q, dict(q, complement_price=2.0)])


@pytest.mark.parametrize("day,hour", [("2026-10-27", 8), ("2026-11-06", 9)])
def test_dst(day, hour):
    assert M.release(day).astimezone(M.SYD).hour == hour


@pytest.mark.parametrize(
    "day", ["2026-10-29", "2026-10-30", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-12-01"]
)
def test_blocked_before_open(day):
    with pytest.raises(ValueError):
        M.lock_day(day, iter(()))


from datetime import date, datetime, timedelta
import csv
import hashlib
import json
import subprocess
import numpy as np
import pandas as pd
from nba_tipmoney_20270101 import build as B, judge as J, power as P, pack as K, offparse


def test_first_post_release_and_exact_snapshot():
    pre = "2026-11-09T20:00:00+11:00"
    snap = "2026-11-09T21:00:00+11:00"
    before = "2026-11-10T08:59:59+11:00"
    after = "2026-11-10T09:10:00+11:00"
    model = quote(
        snap, row_type="model_obs", snapshot_role="production", odds_captured_at=snap, snapshot_created_at=snap
    )
    rows = [model, quote(pre), quote(snap, ou_line=12.5), quote(before), quote(after), quote(after, ou_line=12.5)]
    got, _ = M.lock_day("2026-11-10", rows)
    assert [r["snapshot21"] is not None for r in got] == [False, True]
    assert datetime.fromisoformat(got[0]["before"][0]) == datetime.fromisoformat(before)
    assert all(datetime.fromisoformat(r["cap"]) == datetime.fromisoformat(after) for r in got)


@pytest.mark.parametrize(
    "change",
    [
        {"post_tip": True},
        {"capture_source": "file_mtime"},
        {"capture_source": None},
        {"tip_unknown": True},
        {"late_write": True},
        {"complement_price": None},
        {"complement_price": float("inf")},
        {"price": 1.0},
        {"ou_line": None},
        {"ou_line": 9.0},
        {"captured_at": "2026-11-10T09:10:01"},
        {"tip_off": None},
        {"market": "tov"},
        {"row_type": "settlement"},
        {"price_source": "milestone"},
        {"side": "under"},
        {"recorded_at": "2026-11-10T12:00:00+11:00"},
    ],
)
def test_invalid_obs_never_replaces_a_price(change):
    q = quote("2026-11-10T09:10:00+11:00")
    good = quote("2026-11-10T09:20:00+11:00", price=1.99)
    assert M.lock_day("2026-11-10", [dict(q, **change), good])[0][0]["over"] == 1.99


def test_tip_before_buffer_is_separate_from_missing_price():
    got, c = M.lock_day("2026-11-10", [quote("2026-11-10T08:10:00+11:00", tip_off="2026-11-10T09:10:00+11:00")])
    assert not got and c["tip_before_cutoff"] == 1 and c["no_post_report_quote"] == 0


def test_target_or_tip_conflict():
    q = quote("2026-11-10T09:30:00+11:00")
    for change in ({"target_date": "2026-11-11"}, {"tip_off": "2026-11-10T11:59:00+11:00"}):
        with pytest.raises(ValueError):
            M.lock_day("2026-11-10", [q, dict(q, **change)])


def test_red_ledger_paths_never_open(tmp_path):
    good = tmp_path / "2026-11-10.jsonl"
    good.write_text(json.dumps(quote("2026-11-10T09:10:00+11:00")))
    for d in ["2026-10-29", "2026-10-30", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-12-01"]:
        (tmp_path / (d + ".jsonl")).symlink_to(tmp_path / "unreadable")
    rows, c, s = M.inventory(tmp_path)
    assert len(rows) == 1 and set(s) == {"2026-11-10"}


def test_predicate_before_outcome_projection(monkeypatch, tmp_path):
    def read(path, columns, filters):
        field, op, days = filters[0]
        assert (field, op) == ("game_date", "in")
        assert set(days) == {
            d
            for d in (date(2026, 10, 20) + timedelta(days=i) for i in range(42))
            if d <= date(2026, 11, 29)
            and d.isoformat()
            not in {"2026-10-28", "2026-10-29", "2026-10-31", "2026-11-01", "2026-11-02", "2026-11-03"}
        }
        assert "team_score" not in columns
        return "filtered"

    monkeypatch.setattr(pd, "read_parquet", read)
    assert B.safe_box(tmp_path) == "filtered"


def report(day, rows, slot="05PM"):
    return dict(
        date=day,
        slot=slot,
        err=None,
        n=len(rows),
        noteam=0,
        rows=[
            dict(game_date=date.fromisoformat(day).strftime("%m/%d/%Y"), team="SAS", key=name, status=st)
            for name, st in rows
        ],
    )


def test_same_team_status_validation(tmp_path):
    p = tmp_path / "parsed"
    r = report("2026-11-09", [("one", "questionable")])
    p.write_text(json.dumps(r) + "\n" + json.dumps(report("2026-11-09", [("one", "out")], "05AM")))
    assert B.reports(p, False)["2026-11-09"]["SAS"] == {"one": "questionable"}
    for bad in (
        [r, r],
        [report("2026-11-09", [("one", "out"), ("one", "available")])],
        [report("2026-10-29", [("one", "out")])],
    ):
        p.write_text("\n".join(map(json.dumps, bad)))
        with pytest.raises(ValueError):
            B.reports(p, False)


def test_same_count_can_mean_missing_report_or_available():
    d = "2026-11-09"
    t = M.release(d) + timedelta(minutes=11)
    assert B.classify(d, t, {"a": "available"}, {}, False) == "ok"
    assert B.classify(d, t, {}, {}, False) == "no_official_team_report"
    assert B.classify(d, t, {"a": "available"}, None, False) == "no_2100_roster"
    assert B.classify(d, t, {"a": "out"}, {}, True) == "ambiguous_regular_name"
    assert B.classify(d, t - timedelta(minutes=1), {"a": "out"}, {}, False) == "tip_before_cutoff"


def test_a5_weighted_features_match_binary_training_scale():
    hist = B.absence.Builder()
    keys = B.absence.BOX
    reg = {i: {k: float(i + 10) for k in keys} for i in range(1, 6)}
    hist.logs.update({i: [{"pos": "G" if i % 2 else "C"}] for i in reg})
    tot = {k: 100.0 for k in keys}
    statuses = {1: "out", 2: "doubtful", 3: "questionable", 4: "probable", 5: "available"}
    last = {1, 3, 5}
    w = np.array(B.weighted(hist, reg, tot, last, statuses, "G", 0.25))

    def binary(a):
        d = B.B.inactive_shares(hist, reg, tot, last, a, "G")
        return np.array([d[c] for c in B.B.A])

    assert np.allclose(w, 0.75 * binary({1, 2}) + 0.25 * binary({1, 2, 3}))
    assert w[0] == 2.25 and np.array_equal(binary(set()), np.zeros(25))


def test_literal_new_out_includes_doubtful_to_out_and_excludes_self():
    assert B.named_out({"One": "Doubtful", "Two": "Out", "Three": "Day-To-Day"}) == {"two"}
    assert B.new_teammate_out({"one": "out", "two": "out"}, {"two"}, "other")
    assert not B.new_teammate_out({"one": "out", "two": "out"}, {"two"}, "one")
    assert not B.new_teammate_out({"one": "doubtful"}, set(), "other")


def test_pdf_does_not_open_wrong_slot_or_day(tmp_path):
    for n in ("2026-11-09_05AM.pdf", "2026-10-28_05PM.pdf"):
        with pytest.raises(ValueError):
            offparse.parse(tmp_path / n)


def test_design_gates_and_frozen_family():
    tiny = [dict(day="2026-11-10", over=1.9, under=1.91, L=0.7)]
    assert P.sensitivity(tiny)["opened"] == []
    dense = [dict(tiny[0], day=f"2026-11-{d:02}") for d in range(5, 30) for _ in range(350)]
    power = P.sensitivity(dense)
    assert power["opened"] == ["L"] and power["days"] == 25 and power["lines"] == 8750
    assert P.sensitivity(dense + [dict(tiny[0], day="2026-10-27")]) == power
    with pytest.raises(ValueError):
        P.sensitivity([])


def test_pmf_and_identity_alias_checks():
    r = M.lock_day("2026-11-10", [quote("2026-11-10T09:10:00+11:00", player="Cam Johnson")])[0][0]
    x = dict(
        us=r["us"],
        game=r["game"],
        name="cameronjohnson",
        game_id="12",
        player_id="3138196",
        tip=r["tip"],
        reason="ok",
        new_out="True",
    )
    live = dict(date=np.array([x["us"]]), game_id=np.array([12]), player_id=np.array([3138196]))
    live.update({s: np.full((1, n + 1), 1 / (n + 1)) for s, n in J.YMAX.items()})
    z, miss, unmatched = P.join_quotes([r], [x], live)
    assert len(z) == 1 and z[0]["new_out"] and not miss and not unmatched
    assert P.join_quotes([r], [dict(x, player_id="99")], live)[1] == {"unmatched_identity": 1}
    with pytest.raises(ValueError, match="ambiguous"):
        P.join_quotes([r], [x, x], live)
    live["PTS"][0, 0] = float("nan")
    with pytest.raises(ValueError, match="distribution"):
        P.join_quotes([r], [x], live)


def test_day_cluster_roi_thresholds_and_closed_holm():
    rows = [
        dict(
            day=f"2026-11-{d:02}",
            new_out=(d == 10),
            y=v,
            A5=p,
            AS=0.99,
            L10=0.5,
            L=0.5,
            market=0.5,
            over=2.0,
            under=1.8,
        )
        for d in (10, 11)
        for v, p in [(1, 0.55), (0, 0.46), (0, 0.49)]
    ]
    result = J.metrics(rows, ["L"])
    assert result["primary"]["L"]["holm"] == min(1.0, 2 * result["primary"]["L"]["p"])
    roi = result["roi"]
    assert roi["A5/0.05/all/over"] == dict(n=2, days=2, d=1.0, lo=1.0, hi=1.0)
    assert roi["A5/0.05/all/under"]["n"] == 0 and roi["A5/0.03/all/under"]["d"] == pytest.approx(0.8)
    assert roi["A5/0.03/new_out/over"]["lo"] is None
    assert all("AS" not in k for k in roi) and result["not_open"] == ["market"]


def test_ledger_void_conflict_and_box_fallback(tmp_path):
    day = "2026-11-10"
    line = M.lock_day(day, [quote("2026-11-10T09:10:00+11:00")])[0][0]
    q = dict(
        row_type="settlement",
        game_tag="SAS_PHX",
        player="Test Player",
        market="pts",
        target_date=day,
        actual=12,
        outcome="hit",
    )
    f = tmp_path / (day + ".jsonl")

    def read(rows):
        f.write_text("\n".join(map(json.dumps, rows)))
        return J.settlements({day: dict(path=str(f), sha=J.file_sha(f))}, [line])

    actual = read([q, dict(q, outcome="miss")])
    r = dict(line, game_id=1, player_id=2, L=0.5, new_out=False)
    ids = {(r["us"], 1, 2): 0}
    pmfs = {a + "_PTS": np.full((1, 91), 1 / 91) for a in ("A5", "AS", "L10")}

    def settle(values):
        return J.settled_rows([r], {(1, 2): {"PTS": 1}}, values, ids, pmfs)

    assert settle(actual)[0][0]["y"] == 1 and settle(actual)[1]["ledger_box_difference"] == 1
    assert settle({})[0][0]["y"] == 0
    assert settle(read([dict(q, outcome="void", actual=None)])) == ([], {"void": 1})
    with pytest.raises(ValueError, match="contradictory"):
        read([q, dict(q, actual=13)])
    with pytest.raises(ValueError, match="source ledger changed"):
        J.settlements({day: dict(path=str(f), sha="bad")}, [line])


def synthetic_followup(root, players_per_day=2, n_days=2):
    """Completely artificial markets, outcomes and distributions, including the local sealed files."""
    days = [(date(2026, 11, 5) + timedelta(days=i)).isoformat() for i in range(n_days)]
    attempt = root / "attempt-3"
    attempt.mkdir()
    ledger = root / "ledger"
    ledger.mkdir()
    box = root / "box.csv"
    ids, lines = [], []
    ledgers = {}
    with box.open("w") as bf:
        writer = csv.DictWriter(bf, ["game_id", "player_id", *J.YMAX])
        writer.writeheader()
        for g, day in enumerate(days, 1):
            us = M.us_day(day)
            ledger_file = ledger / (day + ".jsonl")
            local = []
            for pid in range(1, players_per_day + 1):
                ids.append([us, g, pid])
                writer.writerow(dict(game_id=g, player_id=pid, **{s: pid % 9 for s in J.YMAX}))
                for stat in J.YMAX:
                    lines.append(
                        dict(
                            day=day,
                            us=us,
                            game_id=g,
                            player_id=pid,
                            name=f"player{pid}",
                            game="SAS_PHX",
                            stat=stat,
                            line=2.5,
                            over=1.9,
                            under=1.92,
                            new_out=pid % 3 == 1,
                            L=0.48,
                            before=["2026-11-01T00:00Z", 1.8, 2.0],
                            snapshot21=None,
                        )
                    )
                    if pid == 1:
                        local.append(
                            dict(
                                row_type="settlement",
                                game_tag="SAS_PHX",
                                target_date=day,
                                player=f"Player{pid}",
                                market=stat.lower(),
                                actual=None,
                                outcome="void",
                            )
                        )
            ledger_file.write_text("\n".join(map(json.dumps, local)))
            ledgers[day] = dict(path=str(ledger_file), sha=J.file_sha(ledger_file))
    (root / "lines.json").write_text(json.dumps(lines))
    design = dict(
        exp=J.EXP,
        power=dict(opened=["L", "market"]),
        inventory=dict(selected=len(lines)),
        ledger=ledgers,
        ledger_dir=str(ledger),
        unmatched=[],
        panel=str(root),
        files={"box.csv": J.file_sha(box)},
        lines_sha=J.file_sha(root / "lines.json"),
    )
    (root / "design.json").write_text(json.dumps(design))
    meta = dict(
        exp=J.EXP,
        smoke=False,
        model="synthetic",
        runner_sha="synthetic-program",
        files={"nba.00.csv.gz": "fixture"},
    )
    manifest = dict(meta, keys=ids, design=str(root / "design.json"), design_sha=J.file_sha(root / "design.json"))
    m = root / "manifest.json"
    m.write_text(json.dumps(manifest))
    data = dict(
        date=np.array([d for d, g, p in ids]),
        game_id=np.array([g for d, g, p in ids]),
        player_id=np.array([p for d, g, p in ids]),
    )
    for arm in ("A5", "AS", "L10"):
        for stat, n in J.YMAX.items():
            data[f"{arm}_{stat}"] = np.full((len(ids), n + 1), 1 / (n + 1), dtype=np.float32)
    np.savez_compressed(attempt / "pred.npz", **data)
    (attempt / "summary.json").write_text(
        json.dumps(dict(meta, sha256=J.file_sha(attempt / "pred.npz"), rows=len(ids), xgboost="3.4.1"))
    )
    return attempt, m


def test_detached_judge_full_size_and_retry(tmp_path):
    import os
    import time

    a, m = synthetic_followup(tmp_path, 70, 26)
    frozen = tmp_path / "judge.py"
    frozen.write_text(K.seal_judge())
    env = {**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"}
    start = time.monotonic()

    def invoke():
        return subprocess.run(
            [sys.executable, str(frozen), str(a), str(m), J.file_sha(m)],
            cwd=tmp_path,
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=900,
        ).stdout

    output = invoke()
    assert invoke() == output
    elapsed = time.monotonic() - start
    r = json.loads(output.splitlines()[0])
    assert r["inventory"]["selected"] == 7280 and r["lines"] == 7176 and r["days"] == 26
    assert "market" in r["primary"] and len(r["roi"]) == 16 and r["settlement"]["void"] == 104
    assert output.splitlines()[-1].startswith("判決：")
    print(f"synthetic sealed judge: 7,280 lines, two runs in {elapsed:.2f}s")


@pytest.mark.parametrize("field", ["smoke", "files", "sha256", "model", "runner_sha", "rows", "xgboost"])
def test_changed_or_unfinished_attempt_fails_closed(tmp_path, field):
    a, m = synthetic_followup(tmp_path)
    s = a / "summary.json"
    v = json.loads(s.read_text())
    v[field] = "wrong"
    s.write_text(json.dumps(v))
    with pytest.raises(ValueError):
        J.run(a, m, J.file_sha(m))


@pytest.mark.parametrize(
    "change", ["add_day", "box", "lines", "manifest", "missing_player", "bad_distribution", "missing_arm"]
)
def test_damaged_local_seal_or_partial_predictions_refused(tmp_path, change):
    a, m = synthetic_followup(tmp_path)
    h = J.file_sha(m)
    if change == "add_day":
        (tmp_path / "ledger/2026-11-20.jsonl").write_text("")
    elif change in ("box", "lines"):
        f = tmp_path / ("box.csv" if change == "box" else "lines.json")
        f.write_text(f.read_text() + " ")
    elif change == "manifest":
        m.write_text(m.read_text() + " ")
    else:
        f = a / "pred.npz"
        with np.load(f, allow_pickle=False) as z:
            v = {k: z[k] for k in z.files}
        if change == "missing_player":
            v["player_id"][0] = 123456
        elif change == "bad_distribution":
            v["AS_PTS"][0, 1] = float("nan")
        else:
            del v["A5_AST"]
        np.savez_compressed(f, **v)
        s = a / "summary.json"
        v = json.loads(s.read_text())
        v["sha256"] = J.file_sha(f)
        s.write_text(json.dumps(v))
    with pytest.raises(ValueError):
        J.run(a, m, h)


def test_early_name_collision_is_not_resolved_by_order():
    assert B.named_out({"Tést Player": "Out", "Test Player": "OUT"}) == {"testplayer"}
    with pytest.raises(ValueError, match="early statuses"):
        B.named_out({"Tést Player": "Out", "Test Player": "Doubtful"})


def test_arm_input_routing_keeps_box_and_starters_out_of_official_arm():
    # Change the same player's oracle declaration without changing what A5 or L10 saw.
    from nba_tipmoney_20270101 import run_colab as run

    frame = pd.DataFrame({"base": [1.0], "box": [4.0], "official": [2.0], "starter": [1.0], "early": [3.0]})
    cols = ["base", "box"]
    x = run.inference_matrix(frame, ["base", "official"], cols)
    pd.testing.assert_frame_equal(
        x, run.inference_matrix(frame.assign(box=90, starter=0), ["base", "official"], cols)
    )
    assert list(x) == cols and x.iloc[0, 1] == 2
    assert run.inference_matrix(frame.assign(official=0), ["base", "official"], cols).iloc[0, 1] == 0


def test_extra_identity_field_in_pmf_is_not_silently_truncated(tmp_path):
    a, m = synthetic_followup(tmp_path)
    f = a / "pred.npz"
    with np.load(f, allow_pickle=False) as z:
        data = {k: z[k] for k in z.files}
    data["player_id"] = np.r_[data["player_id"], 9999]
    np.savez_compressed(f, **data)
    s = a / "summary.json"
    v = json.loads(s.read_text())
    v["sha256"] = J.file_sha(f)
    s.write_text(json.dumps(v))
    with pytest.raises(ValueError, match="identity"):
        J.load_predictions(a, json.loads(m.read_text()))


def test_nonvoid_unmatched_settlement_keeps_original_profit_gate():
    key = ("2026-11-10", "SAS_PHX", "player", "REB")
    J.verify_unmatched([key], {})
    J.verify_unmatched([key], {key: None})
    with pytest.raises(ValueError, match="unmatched"):
        J.verify_unmatched([key], {key: 0})


@pytest.mark.parametrize("tip", [None, pd.NaT, datetime(2026, 11, 9, 20)])
def test_missing_or_naive_schedule_is_not_eligible(tip):
    assert B.classify("2026-11-09", tip, {"n": "out"}, {}, False) == "unknown_box_tip"
