from datetime import date, timedelta
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "nba_m3_study"), str(HERE.parent / "nba_minutes_m2")]
import fit_m3
import min_corpus_m2


def test_future_appearance_changes_original_proxy():
    def entry(pid):
        return {"name": pid, "starter": True, "status": "played", "pos": "F", "min": 32}

    games = []
    for i in range(7):
        team = {"abbr": "A", "players": {"peer": entry("peer")}, "home": True}
        if i != 5:
            team["players"]["star"] = entry("star")
        games.append(
            (
                date(2026, 1, 1) + timedelta(days=i),
                {
                    "eid": str(i),
                    "spread_home": None,
                    "teams": {"1": team, "2": {"abbr": "B", "players": {}, "home": False}},
                },
            )
        )
    import copy

    for sample, expected in [(games[:6], 0), (games, 32)]:
        tl = fit_m3.S.Timeline(copy.deepcopy(sample))
        assert fit_m3.features(tl, "A", tl.teams["A"][5], "peer", True)[0] == expected


def test_same_day_box_changes_original_m2(monkeypatch):
    athlete = {"athlete": {"id": "9"}, "didNotPlay": True, "reason": "INJURY"}
    summary = {
        "boxscore": {"players": [{"team": {"abbreviation": "DEN"}, "statistics": [{"athletes": [athlete]}]}]}
    }
    monkeypatch.setattr(min_corpus_m2.U, "fetch_summary", lambda *a: summary)
    assert min_corpus_m2.extras("1", "2026-01-01")[1]["DEN"] == {"9"}
    athlete["didNotPlay"] = False
    assert not min_corpus_m2.extras("1", "2026-01-01")[1]["DEN"]


def test_alias_requires_verified_id():
    from nba_identity import roster_player_matches

    assert roster_player_matches("Cam Johnson", {"name": "Cameron Johnson", "player_id": 3138196})
    assert not roster_player_matches("Cam Johnson", {"name": "Cameron Johnson", "player_id": 10})


def fixture_snapshot(
    tmp_path,
    monkeypatch,
    *,
    captured="2026-11-14T21:00:00+11:00",
    side_status=None,
    duplicate=False,
    extracted="2026-11-14T21:00:00",
):
    import hashlib
    import json
    import snapshot as snap
    from nba_prop_training import at

    day = date(2026, 11, 15)
    monkeypatch.setattr(snap.C, "ANALYSIS", tmp_path)
    monkeypatch.setattr(snap.C, "SCHEDULER", tmp_path / "other")
    sid = "20261114-210000-123"
    root = tmp_path / f"{day} NBA Analysis" / "_prediction_snapshots" / sid
    root.mkdir(parents=True)
    tag = "DEN_NOP"
    created = at("2026-11-14T21:00:00+11:00")
    tip = at("2026-11-15T00:00:00Z")
    teams = ("DEN", "NOP")
    players = {
        t: [{"player_id": str(j + 1 + 10 * i), "name": f"{t} {j}", "status": "Active"} for j in range(5)]
        for i, t in enumerate(teams)
    }
    if duplicate:
        players["DEN"][1]["player_id"] = players["DEN"][0]["player_id"]
    roster = {t: [p["name"] for p in ps] for t, ps in players.items()}
    meta = {
        "away": {"abbr": "DEN"},
        "home": {"abbr": "NOP"},
        "date": tip.isoformat(),
        "extracted_at": extracted,
        "availability": {"contract": 1, "status": "verified", "captured_at": captured, "rosters": roster},
    }
    package = {"meta": meta, "injuries": {t: {} for t in teams}, "players": players}
    odds = {
        "away_team": "DEN",
        "home_team": "NOP",
        "event_start_time": tip.isoformat(),
        "target_analysis_date": str(day),
        "extraction_time": created.isoformat(),
    }
    files = {f"nba_game_data_{tag}.json": package, f"Sportsbet_Odds_{tag}.json": odds}
    if side_status is not None:
        files[f"Game_{tag}_Full_Analysis.md.market_legs.json"] = {
            "availability": {"injuries": side_status, "meta": meta}
        }
    entries = []
    for name, v in files.items():
        raw = json.dumps(v).encode()
        (root / name).write_bytes(raw)
        entries.append(dict(name=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
    m = {
        "created_at": created.isoformat(),
        "snapshot_role": "production",
        "target_date": str(day),
        "game_tags": [tag],
        "files": entries,
    }
    (root / "manifest.json").write_text(json.dumps(m))
    return day, tag, {sid: {"created": created, "tip": tip, "legs": set()}}, root


def test_real_boundary_missing_later_archive_and_retry(tmp_path, monkeypatch):
    import json
    import snapshot

    d, t, s, root = fixture_snapshot(tmp_path, monkeypatch)
    (root.parents[1] / f"nba_game_data_{t}.json").write_text("newest is not a decision input")
    s["20261114-211000-999"] = dict(
        next(iter(s.values())), created=next(iter(s.values()))["created"] + timedelta(minutes=10)
    )
    first = snapshot.decision(d, t, s)
    assert first == snapshot.decision(d, t, dict(reversed(list(s.items()))))
    assert first[0]["injuries"] == {"DEN": {}, "NOP": {}} and first[2] == root.name
    payload = root / f"nba_game_data_{t}.json"
    payload.write_text(json.dumps({"new": "tampered"}))
    with pytest.raises(ValueError, match="hash_mismatch"):
        snapshot.decision(d, t, s)
    payload.unlink()
    with pytest.raises(ValueError):
        snapshot.decision(d, t, s)


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"captured": "2026-11-14T21:00:00.000001+11:00"}, "stale"),
        ({"captured": "2026-11-14T20:29:59+11:00"}, "stale"),
        ({"captured": "2026-11-14T20:59:59"}, "stale"),
        ({"side_status": {"DEN": {"DEN 1": "Out"}, "NOP": {}}}, "sidecar"),
        ({"duplicate": True}, "ambiguous_roster"),
        ({"extracted": "2026-11-14T21:00:01"}, "package_after_decision"),
    ],
)
def test_bad_inputs_fail_closed(tmp_path, monkeypatch, kwargs, reason):
    import snapshot

    d, t, s, _ = fixture_snapshot(tmp_path, monkeypatch, **kwargs)
    with pytest.raises(ValueError, match=reason):
        snapshot.decision(d, t, s)


def test_holdout_gate_precedes_file_access(tmp_path):
    import snapshot

    for d in ("2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03", "2026-12-01"):
        with pytest.raises(ValueError, match="outside current dev"):
            snapshot.publication_rows(date.fromisoformat(d), tmp_path / "nonexistent")


def test_exact_tip_and_duplicate_publication_fail(tmp_path, monkeypatch):
    import snapshot

    d, t, s, _ = fixture_snapshot(tmp_path, monkeypatch)
    a = next(iter(s.values()))
    with pytest.raises(ValueError, match="ambiguous first"):
        snapshot.decision(d, t, dict(s, duplicate=a))
    a["tip"] = a["created"]
    with pytest.raises(ValueError, match="not_pretip"):
        snapshot.decision(d, t, s)


def test_fit_data_requires_earlier_day_and_known_final():
    import replay
    from nba_prop_training import at

    cutoff = at("2026-11-14T10:00:00Z")
    template = {"players": {"1": {"y": 27}}, "date": "2026-11-14"}
    earlier = dict(template, final_at="2026-11-14T09:59:59Z")
    rows = [
        earlier,
        dict(earlier, final_at=cutoff.isoformat()),
        dict(earlier, date="2026-11-15"),
        dict(earlier, final_at=None),
        dict(earlier, players={"1": {"y": None}}),
    ]
    assert replay.training(rows, "2026-11-15", cutoff) == [earlier]


def test_market_probe_reads_only_approved_keys_and_preserves_integer_rounding():
    import corpus

    blob = b"game_id,date,player_id,z_minutes_career\n2,2026-11-02,9,\xff\n3,2026-11-14,6,1043\n"
    assert corpus.dated_features(blob, {"date": "2026-11-15", "game_id": "3"}) == {
        "6": {"z_minutes_career": 1043}
    }
    from nba_engine.new_base import model_value

    assert (
        model_value(
            "z_minutes_career",
            corpus.dated_features(blob, {"date": "2026-11-15", "game_id": "3"})["6"]["z_minutes_career"],
        )
        == 1043
    )
    with pytest.raises(ValueError, match="invalid feature lookup"):
        corpus.dated_features(blob, {"date": "2026-11-03", "game_id": "2"})


def test_proxy_ablation_distinguishes_future_return_and_present_dnp():
    import rebuild

    day = date(2026, 11, 15)
    past = {"1": {"average": 30.0, "missed": 0}, "2": {"average": 31.0, "missed": 3}}
    y = {"2": {"status": "played"}}
    args = (past, {"2": 31.0, "3": 19.0}, y, {"3"})
    assert rebuild.proxy_inputs(*args, {("DEN", "1"): [(day, "stamp")]}, "DEN", day)[0] == (
        19.0,
        0.0,
        0.0,
        31.0,
    )
    assert rebuild.proxy_inputs(*args, {("DEN", "1"): [(day + timedelta(days=1), "stamp")]}, "DEN", day)[
        0
    ] == (19.0, 0.0, 30.0, 31.0)


def test_price_free_pack_rejects_duplicate_and_non_dev():
    import csv
    from io import StringIO
    import pack

    x = [0.0] * 23
    x[1], x[3], x[10], x[15], x[16] = 30, -3, 99999, 1, 0.8
    game = {
        "date": "2026-11-15",
        "game_id": "123",
        "players": {"1": {"clean2": x, "y": 22}, "2": {"y": None}},
    }
    f = StringIO()
    assert pack.write_csv([game], f) == 1
    assert list(csv.reader(StringIO(f.getvalue()))) == [
        list(pack.COLUMNS),
        ["2026-11-15", "123", "1", "22", "27", "1", "0.8"],
    ]
    with pytest.raises(ValueError, match="duplicate"):
        pack.write_csv([game, game], StringIO())
    with pytest.raises(ValueError, match="invalid dev"):
        pack.write_csv([dict(game, date="2026-11-03")], StringIO())


def test_ci_requires_independent_days_and_exactly_paired_labels():
    import judge

    rs = [
        {"date": "2026-11-15", "y": 31, "projections": {"a": 30, "b": 28}},
        {"date": "2026-11-16", "y": None, "projections": {"a": 30, "b": 28}},
    ]
    assert judge.comparison(rs, "a", "b", minutes=True)["paired"] == {
        "n": 1,
        "days": 1,
        "delta": -2.0,
        "ci95": None,
    }
    rs.append(dict(rs[0], date="2026-11-16"))
    assert judge.comparison(rs, "a", "b", minutes=True)["paired"]["ci95"] == [-2.0, -2.0]


def test_replay_cannot_mix_rebuilt_source_with_old_result():
    import judge

    src = {
        "input_sha256": "a",
        "date": "2026-11-15",
        "snapshot": "x",
        "decision": "t",
        "final_at": "u",
        "legs": [],
        "players": {},
    }
    out = dict(src, minutes=[])
    judge.verify_pairs({"1": src}, {"1": out})
    with pytest.raises(ValueError, match="source changed"):
        judge.verify_pairs({"1": src}, {"1": dict(out, input_sha256="different")})
    with pytest.raises(ValueError, match="missing or unexpected"):
        judge.verify_pairs({"1": src}, {})


def test_retraining_proxy_uses_return_proof_strictly_before_cutoff():
    from nba_prop_training import at
    from replay import training_row

    r = dict(old3=[66.0, 66.0, 12.0, 12.0], inferred=45.0)
    future = [[20.0, "2026-11-15T02:00:00Z"], [25.0, "2026-11-15T03:00:00Z"]]
    cutoff = at("2026-11-15T03:00:00Z")
    assert training_row(r, future, cutoff)["old3"] == [41.0, 41.0, 12.0, 12.0]
    assert r["old3"] == [66.0, 66.0, 12.0, 12.0]
    assert training_row(r, future, at("2026-11-16T03:00:00Z")) == r


def test_paired_judge_rejects_shifted_targets():
    import judge

    leg = {"player_id": "1", "stat": "PTS", "line": 10.0, "p_ms4": 0.5}
    src = {
        "input_sha256": "a",
        "date": "2026-11-15",
        "snapshot": "x",
        "decision": "t",
        "final_at": "u",
        "legs": [dict(leg=leg, y=1)],
        "players": {"1": {"y": 30}},
    }
    row = {"pid": "1", "stat": "PTS", "line": 10.0, "y": 1, "p": {"fixed_clean": 0.5}}
    out = dict(src, minutes=[{"pid": "1", "y": 30}], legs=[row])
    judge.verify_pairs({"1": src}, {"1": out})
    for change in (dict(legs=[dict(row, y=0)]), dict(minutes=[{"pid": "1", "y": 28}]), dict(final_at="v")):
        with pytest.raises(ValueError):
            judge.verify_pairs({"1": src}, {"1": dict(out, **change)})


def test_two_copies_and_exact_freshness_boundary(tmp_path, monkeypatch):
    import json
    import shutil
    import snapshot

    day, tag, published, first = fixture_snapshot(tmp_path, monkeypatch, captured="2026-11-14T20:30:00+11:00")
    other = tmp_path / "other" / first.relative_to(tmp_path)
    shutil.copytree(first, other)
    expected = snapshot.decision(day, tag, published)
    f = first / f"Sportsbet_Odds_{tag}.json"
    f.unlink()
    assert snapshot.decision(day, tag, published) == expected
    path = other / "manifest.json"
    path.write_text(json.dumps(dict(json.loads(path.read_bytes()), snapshot_role="retry")))
    with pytest.raises(ValueError, match="conflicting_snapshot_copies"):
        snapshot.decision(day, tag, published)


def test_legacy_ids_use_only_unambiguous_prior_same_team_boxes():
    from rebuild import decision_ids

    players = {
        "DEN": [
            {"name": "José Fox", "player_id": "12"},
            {"name": "Mystery", "player_id": "13"},
            {"name": "Two People", "player_id": "14"},
            {"name": "Native", "player_id": "20", "player_id_source": "espn"},
        ]
    }

    def row(name, pid, team="DEN"):
        return dict(name=name, espn_id=pid, team=team)

    before = dict(
        date="2026-10-23",
        players=[
            row("Jose Fox", "88"),
            row("Mystery", "13", "CHI"),
            row("Two People", "89"),
            row("Two People", "90"),
        ],
    )
    same_day = dict(date="2026-10-24", players=[row("Mystery", "99")])
    mapped = decision_ids(players, [before, same_day], date(2026, 10, 24))
    assert [p["player_id"] for p in mapped["DEN"]] == ["88", "nbacom/13", "nbacom/14", "20"]
    assert players["DEN"][0]["player_id"] == "12"
    assert decision_ids(players, [same_day, before], date(2026, 10, 24)) == mapped


def test_clean_probabilities_ignore_postgame_dnp_and_return_evidence():
    from nba_engine.tests.test_engine import _m2_game
    from rebuild import capture
    from replay import FIXED, minutes

    odds, package = _m2_game("Out")
    package["minutes_context"]["m3_history"] = {"AAA": {"AAA9": {"missed": 0, "average": 30.0}}, "BBB": {}}
    package["meta"]["availability"] = {
        "rosters": {
            "AAA": [p["name"] for p in package["players"]["AAA"]],
            "BBB": [p["name"] for p in package["players"]["BBB"]],
        }
    }
    old = {"AAA": (0.0, 0.0, 0.0, 0.0), "BBB": (0.0, 0.0, 0.0, 0.0)}
    first, legs = capture(odds, package, old)
    changed, again = capture(odds, package, dict(old, AAA=(15.0, 10.0, 30.0, 20.0)))
    assert first and [l.p_ms4 for l in legs] == [l.p_ms4 for l in again]
    before, after = next((r, changed[k]) for k, r in first.items() if k[0] == "AAA")
    assert before["clean3"] == after["clean3"] and before["clean3"][0] == 30
    assert before["clean2"] == after["clean2"] and before["clean2"][20] == 26
    assert minutes(before, "proxy", FIXED) != minutes(after, "proxy", FIXED)
    assert minutes(before, "clean", FIXED) == minutes(after, "clean", FIXED)


def test_local_bundle_checks_bytes_and_preserves_previous_bundle(tmp_path, monkeypatch):
    import hashlib
    import json
    import zipfile
    import pack

    p = tmp_path / "sample.csv"
    p.write_bytes(b"known")
    monkeypatch.setattr(pack.C, "OUT", tmp_path)
    monkeypatch.setattr(pack.C, "result_files", lambda: [p])
    (tmp_path / "verdict.json").write_text(
        json.dumps({"sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()}})
    )
    pack.local_bundle()
    out = next(tmp_path.glob("*.zip"))
    before = out.read_bytes()
    with zipfile.ZipFile(out) as result:
        assert result.read(p.name) == b"known"
    p.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="changed since verdict"):
        pack.local_bundle()
    assert out.read_bytes() == before
