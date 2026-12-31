"""Synthetic late prices, settlement delays, existing SGM selectors and the shared one-open gate."""

import csv
from datetime import date, datetime, time, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import local_b as B
from nba_engine.slips import joint
from nba_engine import model

sys.modules["joint_base"] = joint


def games(n=37):
    start = date(2026, 10, 21)
    out = []
    for j in range(n):
        d = start + timedelta(days=j)
        if str(d) in B.D.HOLDOUT:
            continue
        at = datetime.combine(d - timedelta(days=1), time(21), B.D.SYDNEY)
        tip = at + timedelta(hours=15)
        rows = []
        for i in range(6):
            stat = B.STATS[i % 4]
            p = 1.35
            old = model.ms2_prob(stat, p, 0.76)
            leg = SimpleNamespace(
                player=f"Player {chr(65 + i)}",
                team="A" if i % 2 else "B",
                stat=stat,
                line=3,
                price=p,
                p_c=0.8,
                p_s=0.78,
                availability="ok",
                flags=[],
                hit_l10=0.9,
                hit_l5=0.9,
                cov=0.1,
                l3_avg=6,
                avg=6,
                median=6,
                market=1 / p,
                minutes_l10=30,
            )
            state = "void" if (i + j) % 19 == 0 else "miss" if (i + j) % 4 == 0 else "hit"
            rows.append(
                dict(
                    date=str(d),
                    game="A_B",
                    player=leg.player,
                    player_id=str(i + 1),
                    team=leg.team,
                    leg=leg,
                    line=3,
                    price=p,
                    stat=stat,
                    old=old,
                    i493=old,
                    minutes=30,
                    games=[],
                    mins=[],
                    fallback=False,
                    model=dict.fromkeys(["base", "risk", "band"], 0.8 if i % 2 else 0.72),
                    state=state,
                    settled=(tip + timedelta(hours=3)).timestamp(),
                    decision_at=at.isoformat(),
                    tip_at=tip.isoformat(),
                )
            )
        out.append(
            dict(
                day=str(d),
                game="A_B",
                decision_at=at.isoformat(),
                tip_at=tip.isoformat(),
                rows=rows,
                phase="REGULAR_SEASON",
            )
        )
    return out


def book_for(items):
    book = {}
    for g in items:
        decision, tip = (B.D.stamp(g[k], k).timestamp() for k in ("decision_at", "tip_at"))
        for size in (2, 3, 4):
            for c in B.itertools.combinations(g["rows"], size):
                key = B.S.ticket_id((r["player"], r["stat"], r["line"]) for r in c)
                book[g["day"], g["game"], key] = [
                    (decision - 1, tip, "ok", 2.3),
                    (decision + 1, tip, "ok", 9.0),
                ]
    return book


def test_day_forward_and_three_payouts():
    items = games()
    book = book_for(items)
    res = B.evaluation(items, ["risk"], {}, book)
    assert list(res["daily_weights"].values())[0] == {"risk": None}
    assert res["coverage"]["void"] > 0
    comp = res["arms"]["risk"]["vs"]["current"]
    assert comp["counts"]["pairs"] > 15 and comp["counts"]["candidate/void"] > 0
    assert comp["quote_over_product_candidate"]["delta"] == pytest.approx(2.3 / 1.35**3)
    for k in ("plain", "refund", "bonus_bet", "implied_margin_candidate"):
        assert k in comp
    for formula in B.S.FORMULAS:
        item = comp[formula + "_candidate"]
        assert item["total_u"] == pytest.approx(item["delta"] * item["n"])
        assert item["pct_of_issued_face"] == pytest.approx(100 * item["delta"])
    assert res == B.evaluation(items, ["risk"], {}, book)
    c = B.slips(items[0], "current", None, {})
    for state, expected in [("void", (0, 0, 0)), ("hit", (1.3, 1.3, 1.3)), ("miss", (-1, -0.3, 0))]:
        for l in c:
            l.row["state"] = "hit"
        c[0].row["state"] = state
        got = B.ticket(items[0], c, "current", {}, book)["money"]
        assert [got[k] for k in ("plain", "refund", "bonus_bet")] == pytest.approx(expected)
    assert B.ticket(items[0], c, "current", {}, {})["money"] is None
    # Even an earlier date's result is inaccessible at/equal to today's decision.
    cutoff = B.D.stamp(items[-1]["decision_at"], "at").timestamp()
    for g in items:
        for r in g["rows"]:
            r["settled"] = cutoff
    assert B.fit([r for g in items for r in g["rows"]], "risk", cutoff) is None


def test_shared_confirm_evaluates_banker_and_candidate():
    items = games(32)[-3:]
    # Synthetic confirm exercises the evaluator with pre-frozen weights; no December file.
    rep = B.evaluation(items, ["selection"], {}, book_for(items), {"selection": 0.4})
    assert set(rep["arms"]) == {"i493", "selection"}
    assert rep["arms"]["i493"]["passed"] is False
    c = rep["arms"]["i493"]["vs"]["banker_old"]
    assert c["counts"]["pairs"] == 3 and set(B.S.FORMULAS) <= set(c)


def test_latest_quote_closed_stale_conflict_and_tip():
    assert B.before_quote([(0, 9000, "ok", 3.0)], 6000, 9000) is None
    assert B.before_quote([(1, 50, "ok", 3.0), (12, 50, "suspended", None)], 20, 50) is None
    with pytest.raises(ValueError):
        B.before_quote([(1, 49, "ok", 3.0)], 20, 50)
    with pytest.raises(ValueError):
        B.before_quote([(1, 50, "ok", float("nan"))], 20, 50)


def test_input_date_identity_and_void(tmp_path):
    g = games(1)[0]
    r0 = g["rows"][0]

    def csvfile(rows):
        path = tmp_path / "legs.csv"
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, B.MARKET_FIELDS)
            w.writeheader()
            w.writerows(rows)
        return path

    row = {k: r0[k] for k in B.MARKET_FIELDS if k in r0}
    at = B.D.stamp(r0["decision_at"], "at")
    row.update(
        inputs_asof=(at - timedelta(seconds=1)).isoformat(),
        p_s4=0.76,
        p_ms4=r0["old"],
        settled_at=datetime.fromtimestamp(r0["settled"], B.D.SYDNEY).isoformat(),
        outcome="void",
        why="",
    )
    out, _ = B.markets(csvfile([row]), "dev")
    later = {**row, "decision_at": (at + timedelta(minutes=12)).isoformat(), "price": 7.0}
    actual, audit = B.markets(csvfile([row, later]), "dev", {(row["date"], row["game"]): at})
    assert len(next(iter(actual.values()))) == 1 and audit["later_snapshot"] == 1
    assert next(iter(out.values()))[0]["state"] == "void"
    for mod in [
        dict(inputs_asof=at.isoformat()),
        dict(p_ms4=0.45),
        dict(date="2026-10-29"),
        dict(date="2026-12-01"),
        dict(settled_at=at.isoformat()),
        dict(player_id=""),
        dict(price=float("nan")),
    ]:
        with pytest.raises(ValueError):
            B.markets(csvfile([{**row, **mod}]), "dev")
    with pytest.raises(ValueError):
        B.markets(csvfile([row, row]), "dev")


def test_shared_december_lock_precedes_io(tmp_path, monkeypatch):
    import forecast
    from argparse import Namespace

    with pytest.raises(B.D.DecemberLocked):
        B.analyze(Namespace(legs=tmp_path / "does-not-exist"), "confirm", ["band"])
    g = {"tip_at": "2026-12-08T10:00:00+11:00", "decision_at": "2026-12-07T21:00:00+11:00"}
    with pytest.raises(B.D.DecemberLocked):
        forecast.slate("2026-12-08", [g], None, None)
    gate = tmp_path / "shared.json"
    monkeypatch.setattr(B.D, "record_path", lambda: gate)
    a = tmp_path / "synthetic.csv"
    a.write_text("synthetic")
    B.D.open_december("synthetic authorization", [a])
    with pytest.raises(B.D.DecemberLocked):
        B.D.open_december("synthetic authorization", [a])
    assert gate.is_file()


def test_only_stage_a_survivors_and_checked_bundle(tmp_path):
    bundle = tmp_path / "candidate.zip"
    bundle.write_bytes(b"synthetic")
    ref = dict(
        experiment="EXP-20261228-04", bundle_sha=B.sha(bundle), arms={a: {"passed": False} for a in B.ARMS}
    )
    with pytest.raises(ValueError, match="passed A"):
        B.eligible(ref, bundle)
    ref["arms"]["joint"]["passed"] = True
    assert B.eligible(ref, bundle) == ["joint"]
    bundle.write_bytes(b"changed")
    with pytest.raises(ValueError, match="mismatch"):
        B.eligible(ref, bundle)


def test_missing_or_extra_games_do_not_change_calendar(tmp_path):
    import json

    g = games(1)[0]
    folder = tmp_path / (g["day"] + " NBA Analysis") / "_prediction_snapshots" / "2100"
    folder.mkdir(parents=True)
    f = folder / "manifest.json"
    f.write_text(
        json.dumps(
            dict(
                snapshot_role="production",
                target_date=g["day"],
                created_at=g["decision_at"],
                game_tags=["A_B"],
            )
        )
    )
    cal = B.published_calendar(tmp_path, "dev")
    assert set(cal) == {(g["day"], "A_B")}
    with pytest.raises(ValueError, match="mismatch"):
        B.check_calendar({}, cal, "dev")
    with pytest.raises(ValueError, match="incomplete Oct"):
        B.check_calendar({(g["day"], "A_B", g["decision_at"], g["tip_at"]): []}, cal, "dev")


def test_raw_history_reader_excludes_dates_before_open(tmp_path, monkeypatch):
    import forecast
    import nba_espn_league as league

    read = []
    monkeypatch.setattr(league, "_read", lambda path: read.append(path.stem) or [1])
    board = tmp_path / "scoreboard"
    with forecast.history_window(date(2026, 11, 9)):
        for day in ("2026-10-28", "2026-10-29", "2026-11-01", "2026-11-02"):
            assert league._read(board / (day + ".json")) == []
        assert league._read(board / "2026-11-08.json") == [1]
        with pytest.raises(ValueError):
            league._read(board / "2026-11-09.json")
    assert read == ["2026-11-08"]


def test_all_market_players_receive_full_prior_but_game_uses_current(monkeypatch):
    import forecast, sgm_model as M

    g = games(1)[0]
    prior = {"prior": {s: np.linspace(1, 0.001, M.TOP[s] + 1).tolist() for s in M.STATS}}
    players = {r["player_id"]: forecast.cold_player(r["team"], prior) for r in g["rows"]}
    dist = dict(
        day=g["day"],
        game=g["game"],
        decision_at=g["decision_at"],
        players=players,
        missing={"1": "history_lt5"},
    )
    B.overlay(g, dist, {"A": "A", "B": "B"}, False)
    assert all(r["fallback"] and B.blend(r, "risk", 0.8) == r["old"] for r in g["rows"])
    dist["day"] = "2026-11-10"
    with pytest.raises(ValueError):
        B.overlay(g, dist, {}, False)


def test_confirmation_waits_for_final_settlement_grace():
    cut = datetime(2027, 1, 3, tzinfo=B.D.SYDNEY)
    with pytest.raises(B.D.DecemberLocked):
        B.confirmation_ready(cut - timedelta(microseconds=1))
    B.confirmation_ready(cut)


def test_frozen_ledger_cannot_drop_or_move_a_published_leg():
    sidecar = dict(legs=[dict(player="A", team="B", market="pts", line=3.0, side="over", price=1.4)])
    rows = [dict(player="A", team="B", stat="PTS", line=3, price=1.4)]
    B.check_offered(rows, sidecar)
    for changed in ([], rows * 2, [{**rows[0], "price": 1.5}], [{**rows[0], "line": 4}]):
        with pytest.raises(ValueError):
            B.check_offered(changed, sidecar)


def test_native_quote_join_and_source_conflicts():
    import native_b as N

    g = games(1)[0]
    d, tag = g["day"], g["game"]
    t = B.D.stamp(g["decision_at"], "decision")
    at = (t - timedelta(seconds=1)).isoformat()
    combo = [
        dict(player=r["player"], market=B.MARKET[r["stat"]], line=r["line"], side="over")
        for r in g["rows"][:3]
    ]
    base = dict(target_date=d, game_tag=tag, snapshot_id="sealed", combo_id="1", tip_off=g["tip_at"])
    legrow = dict(base, row_type="sgm_obs", legs=combo)
    quote = dict(
        base,
        row_type="sgm_price_obs",
        status="ok",
        captured_at=at,
        requested_at=at,
        legs=3,
        late_write=False,
        post_tip=False,
        tip_unknown=False,
        sportsbet_sgm_price=2.3,
    )
    material = [legrow, quote, dict(quote, captured_at=t.isoformat(), sportsbet_sgm_price=6)]
    shots = {tag: (t, {"event_start_time": g["tip_at"]}, {})}
    rows, missing = N.quote_rows(material, shots)
    assert len(rows) == 2 and missing == {"no_bound_quote": 1}
    assert (
        B.before_quote(
            [
                (
                    B.D.stamp(x["quoted_at"], "t").timestamp(),
                    B.D.stamp(x["tip_at"], "tip").timestamp(),
                    x["status"],
                    x["sgm_price"],
                )
                for x in rows
            ],
            t.timestamp(),
            B.D.stamp(g["tip_at"], "tip").timestamp(),
        )
        == 2.3
    )
    assert N.quote_rows([quote], shots)[1]["no_leg_identity"] == 1
    with pytest.raises(ValueError):
        N.quote_rows([legrow, dict(legrow, legs=combo[:-1]), quote], shots)
    with pytest.raises(ValueError):
        N.quote_rows([legrow, dict(quote, legs=2)], shots)


def test_b_selection_cannot_buy_easier_lines_than_existing_three():
    g = games(1)[0]
    for i, r in enumerate(g["rows"]):
        r["model"]["base"] = 0.85 if i >= 3 else 0.69
        r["old"] = 0.88 if i < 3 else 0.65
    current = B.slips(g, "current", None, {})
    pick = B.slips(g, "selection", 1.0, {})
    src = sorted(l.row["model"]["base"] for l in current)
    got = sorted(l.row["model"]["base"] for l in pick)
    assert (
        max(abs(p - q) for p, q in zip(src, got)) <= 0.01
        and 0 <= B.math.prod(src) - B.math.prod(got) <= 0.005
    )


def test_direct_readers_cannot_open_confirmation_early(tmp_path):
    import forecast

    with pytest.raises(B.D.DecemberLocked):
        B.published_sheets(tmp_path, "confirm")
    with pytest.raises(B.D.DecemberLocked):
        B.markets(tmp_path / "unopened", "confirm")
    with pytest.raises(B.D.DecemberLocked):
        with forecast.history_window(date(2026, 12, 9)):
            pass


def test_native_verified_settlement_void_pending_and_contradiction():
    import native_b as N

    g = games(1)[0]
    tip, decision = (B.D.stamp(g[k], k) for k in ("tip_at", "decision_at"))
    single = (decision - timedelta(minutes=4)).isoformat()
    r = g["rows"][1]
    leg = dict(
        player=r["player"],
        player_id=r["player_id"],
        market=B.MARKET[r["stat"]],
        price=r["price"],
        line=r["line"],
        team=r["team"],
        p_ms4=r["old"],
        p_s4=0.76,
    )
    shots = {
        g["game"]: (
            decision,
            dict(event_start_time=tip.isoformat()),
            dict(odds_extraction_time=single, legs=[leg]),
        )
    }
    common = dict(
        row_type="settlement",
        player=r["player"],
        market=leg["market"],
        line=r["line"],
        game_tag=g["game"],
        target_date=g["day"],
        results_sha256="a" * 64,
        settled_at=(tip + timedelta(hours=3)).isoformat(),
    )
    for actual, state in ((None, "void"), (4, "hit"), (0, "miss")):
        rows = list(N.native_legs([{**common, "outcome": state, "actual": actual}], shots, g["day"]))
        assert rows[0]["outcome"] == state and rows[0]["inputs_asof"] == single
    assert list(N.native_legs([], shots, g["day"]))[0]["outcome"] is None
    with pytest.raises(ValueError):
        list(N.native_legs([{**common, "actual": 0, "outcome": "hit"}], shots, g["day"]))
    with pytest.raises(ValueError):
        list(
            N.native_legs(
                [{**common, "actual": 4, "outcome": "hit"}, {**common, "actual": None, "outcome": "void"}],
                shots,
                g["day"],
            )
        )
    assert len(N.paths(Path("/synthetic"), "confirm")) == 24
    assert set(N.paths(Path("/synthetic"), "dev")).isdisjoint(B.D.HOLDOUT)


def test_native_history_to_b_verdict_with_complete_published_sheets(tmp_path, monkeypatch):
    """Exercise native input and the normal B evaluator. Only the distribution model/source is synthetic."""
    import gzip, json, hashlib
    from contextlib import nullcontext
    import native_b as N

    analysis = tmp_path / "analysis"
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    items = games(41)
    items = items[:7] + items[-5:]
    for g in items:
        day, tag = g["day"], g["game"]
        tip, at = (B.D.stamp(g[k], k) for k in ("tip_at", "decision_at"))
        single = (at - timedelta(seconds=1)).isoformat()
        book = dict(away_team="A", home_team="B", event_start_time=tip.isoformat(), player_props={})
        players = {"A": [], "B": []}
        side = dict(odds_extraction_time=single, legs=[])
        events = []
        for r in g["rows"]:
            s, p, t = r["stat"], r["player"], r["team"]
            category = {"PTS": "points", "REB": "rebounds", "AST": "assists", "FG3M": "threes_made"}[s]
            book["player_props"].setdefault(category, {})[p] = {"lines": {"3": 1.35}}
            players[t].append(dict(name=p, player_id=r["player_id"], gamelog={s: [6] * 10, "MIN": [32] * 10}))
            leg = dict(
                player=p,
                player_id=r["player_id"],
                team=t,
                market=B.MARKET[s],
                line=3,
                price=1.35,
                p_s4=0.76,
                p_ms4=r["old"],
            )
            side["legs"].append(leg)
            state = r["state"]
            events.append(
                dict(
                    leg,
                    row_type="settlement",
                    target_date=day,
                    game_tag=tag,
                    outcome=state,
                    actual=None if state == "void" else 4 if state == "hit" else 0,
                    results_sha256="a" * 64,
                    settled_at=(tip + timedelta(hours=3)).isoformat(),
                )
            )
        for j, combo in enumerate(B.itertools.combinations(side["legs"], 3)):
            base = dict(
                target_date=day,
                game_tag=tag,
                snapshot_id="synthetic",
                combo_id=str(j),
                tip_off=tip.isoformat(),
            )
            events.append(dict(base, row_type="sgm_obs", legs=combo))
            events.append(
                dict(
                    base,
                    row_type="sgm_price_obs",
                    legs=3,
                    status="ok",
                    requested_at=single,
                    captured_at=single,
                    sportsbet_sgm_price=2.3,
                    post_tip=False,
                    tip_unknown=False,
                    late_write=False,
                )
            )
        (ledger / (day + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in events))
        folder = analysis / (day + " NBA Analysis") / "_prediction_snapshots" / "synthetic"
        folder.mkdir(parents=True)
        us = B.forecast.history_cutoff_day(g["tip_at"])
        pkg = dict(
            meta=dict(
                history_date_to=(us - timedelta(days=1)).strftime("%m/%d/%Y"),
                roster_season="2026-27",
                season_phase="REGULAR_SEASON",
                date=g["tip_at"],
            ),
            players=players,
        )
        files = []
        for name, data in [
            (f"Sportsbet_Odds_{tag}.json", book),
            (f"nba_game_data_{tag}.json", pkg),
            (f"Game_{tag}_Full_Analysis.md{B.SIDECAR_SUFFIX}", side),
        ]:
            b = json.dumps(data).encode()
            (folder / name).write_bytes(b)
            files.append(dict(name=name, bytes=len(b), sha256=hashlib.sha256(b).hexdigest()))
        (folder / "manifest.json").write_text(
            json.dumps(
                dict(
                    files=files,
                    target_date=day,
                    snapshot_role="production",
                    game_tags=[tag],
                    created_at=at.isoformat(),
                )
            )
        )
    args = SimpleNamespace(
        legs=tmp_path / "legs",
        quotes=tmp_path / "quotes",
        analysis=analysis,
        distributions=tmp_path / "dist.gz",
        bundle=tmp_path / "fake-model",
    )
    N.project(N.paths(ledger, "dev"), analysis, "dev", args.legs, args.quotes)
    monkeypatch.setattr(
        B.forecast, "load_bundle", lambda p: nullcontext((None, dict(bundle_sha="synthetic"), dict(joint={})))
    )
    monkeypatch.setattr(B.forecast.F, "load_prior", lambda: ([], {}, dict(A=1, B=2), {}))

    def projections(day, games, prior, model):
        for g in games:
            curves = {"prior": {s: np.linspace(1, 0.001, B.TOP[s] + 1).tolist() for s in B.STATS}}
            yield dict(
                day=day,
                game=g["game"],
                decision_at=g["decision_at"],
                missing={},
                bundle_sha="synthetic",
                history_through=(B.forecast.history_cutoff_day(g["tip_at"]) - timedelta(days=1)).strftime(
                    "%m/%d/%Y"
                ),
                players={
                    pid: {**B.forecast.cold_player(prior[2][team], curves), "minutes": 30}
                    for pid, team in g["required"].items()
                },
            )

    monkeypatch.setattr(B.forecast, "slate", projections)
    res = B.analyze(args, "dev", ["risk"])
    assert res["chosen"] is None and res["arms"]["risk"]["vs"]["current"]["counts"]["pairs"] == 5
    assert res["coverage"]["eligible"] == len(items) * 6 and res["source_exclusions"] == {}
    with gzip.open(args.distributions, "rt") as f:
        assert len(list(f)) == len(items)
    assert res == B.analyze(args, "dev", ["risk"])
    args.forecasts, args.distributions = args.distributions, tmp_path / "cached-copy.gz"
    args.forecasts_sha = B.sha(args.forecasts)
    monkeypatch.setattr(B.forecast, "slate", lambda *args: pytest.fail("must consume the frozen export"))
    assert res == B.analyze(args, "dev", ["risk"])
    with gzip.open(args.forecasts, "at") as f:
        f.write("{}\n")
    with pytest.raises(ValueError, match="unregistered"):
        B.analyze(args, "dev", ["risk"])
    args.forecasts_sha = B.sha(args.forecasts)
    with pytest.raises(ValueError, match="extra cached"):
        B.analyze(args, "dev", ["risk"])


def test_confirmation_cli_rechecks_dev_and_opens_once_for_both(tmp_path, monkeypatch):
    import json, native_b

    a, bundle, dl, dq, reg, out, dist, lock = [
        tmp_path / k for k in ("a", "bundle", "devlegs", "devquotes", "reg", "out", "dist", "lock")
    ]
    for f in (bundle, dl, dq):
        f.write_text("artificial input")
    a.write_text(
        json.dumps(
            dict(
                experiment="EXP-20261228-04",
                bundle_sha=B.sha(bundle),
                arms={k: {"passed": k == "risk"} for k in B.ARMS},
            )
        )
    )
    frozen = dict(
        chosen="risk",
        weights={"risk": 0.4},
        daily_weights={},
        arms={"risk": {"passed": True}},
        coverage={},
        source_exclusions={},
    )
    reg.write_text(
        json.dumps(
            dict(
                frozen,
                code=B.code_hash(),
                bundle=B.sha(bundle),
                a_report=B.sha(a),
                dev_legs=B.sha(dl),
                dev_quotes=B.sha(dq),
                register=dict(dates=B.CONFIRM, hypotheses=["EXP-20261228-04", "I493"]),
            )
        )
    )
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    (ledger / "2026-12-08.jsonl").write_text("synthetic only")
    args = [
        "local_b.py",
        "confirm",
        "--ledger",
        str(ledger),
        "--analysis",
        str(tmp_path / "analysis"),
        "--bundle",
        str(bundle),
        "--a-report",
        str(a),
        "--registration",
        str(reg),
        "--registration-sha",
        B.sha(reg),
        "--dev-legs",
        str(dl),
        "--dev-quotes",
        str(dq),
        "--distributions",
        str(dist),
        "--out",
        str(out),
        "--approval",
        "synthetic",
        "-f",
        "kernel.json",
    ]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(B, "confirmation_ready", lambda now: None)
    monkeypatch.setattr(B.D, "record_path", lambda: lock)
    calls = []

    def analyze(args, window, arms, weights=None):
        if window == "dev":
            assert args.legs == dl and args.quotes == dq
            return frozen
        assert lock.exists() and B.forecast.CONFIRM_OPEN.get() and weights == {"risk": 0.4}
        calls.append("both")
        return {"arms": {"i493": {}, "risk": {}}}

    def project(paths, analysis, window, legs, quotes):
        assert len(paths) == 24 and all(p.parent != ledger for p in paths.values())
        assert B.forecast.CONFIRM_OPEN.get() and paths["2026-12-08"].read_text() == "synthetic only"
        calls.append("project")
        return {}

    monkeypatch.setattr(B, "analyze", analyze)
    monkeypatch.setattr(native_b, "project", project)
    dl.write_text("changed")
    with pytest.raises(ValueError):
        B.main()
    assert not lock.exists() and not calls
    dl.write_text("artificial input")
    B.main()
    assert calls == ["project", "both"] and set(json.loads(out.read_text())["arms"]) == {"risk", "i493"}
    assert not B.forecast.CONFIRM_OPEN.get()
    with pytest.raises(B.D.DecemberLocked):
        B.main()
    assert calls == ["project", "both"]


def test_present_frozen_m3_scores_cannot_be_replaced_or_dropped():
    g = games(1)[0]
    r = g["rows"][0]
    row = dict(r, p_s4=0.76, p_ms4=r["old"])
    leg = dict(
        player=r["player"],
        team=r["team"],
        market=B.MARKET[r["stat"]],
        line=r["line"],
        price=r["price"],
        p_s4=0.76,
        p_ms4=r["old"],
        player_id=r["player_id"],
    )
    B.check_offered([row], {"legs": [leg]})
    for bad in [dict(p_s4=0.3), dict(p_ms4=""), dict(player_id="999")]:
        with pytest.raises(ValueError):
            B.check_offered([{**row, **bad}], {"legs": [leg]})


def test_missing_archive_fields_recover_only_from_same_sealed_market():
    import native_b as N

    g = games(1)[0]
    r = g["rows"][0]
    leg = dict(player=r["player"], team=r["team"], market=B.MARKET[r["stat"]], line=3, price=1.35, p_s4=None)
    fixed = SimpleNamespace(
        player=r["player"],
        team=r["team"],
        stat=r["stat"],
        line=3,
        price=1.35,
        player_id="1",
        p_s4=0.76,
        p_ms4=r["old"],
    )
    result = N.recover_fields([leg], [fixed])
    assert result[0]["p_ms4"] == r["old"] and result[0]["player_id"] == "1"
    assert not leg.get("p_ms4")
    assert N.recover_fields([leg], [])[0].get("p_ms4") is None
    with pytest.raises(ValueError):
        N.recover_fields([leg], [fixed, fixed])


def test_projection_failure_leaves_no_partial_files_and_allows_retry(tmp_path, monkeypatch):
    import native_b as N

    day = "2026-11-10"
    source = tmp_path / "input.jsonl"
    source.write_text("corrupt\n")
    outputs = [tmp_path / "legs.csv", tmp_path / "quotes.csv"]
    monkeypatch.setattr(B, "published_sheets", lambda *_: {(day, "A_B"): None})
    with pytest.raises(ValueError):
        N.project({day: source}, tmp_path, "dev", *outputs)
    assert not any(p.exists() for p in outputs)
    monkeypatch.setattr(B, "published_sheets", lambda *_: {})
    N.project({}, tmp_path, "dev", *outputs)
    N.project({}, tmp_path, "dev", *outputs)
    outputs[1].write_text("unrelated existing file")
    with pytest.raises(ValueError):
        N.project({}, tmp_path, "dev", *outputs)
    assert outputs[1].read_text() == "unrelated existing file"


@pytest.mark.parametrize("name", ["repair_bulls.py", "espn_bulls_sha256.json"])
def test_repair_inputs_bound_to_b_registration(monkeypatch, name):
    original = B.code_hash()
    sha = B.sha
    monkeypatch.setattr(B, "sha", lambda p: "0" * 64 if p == HERE / name else sha(p))
    assert B.code_hash() != original


def test_official_and_book_tips_are_verified_against_their_own_sources():
    import native_b as N

    g = games(1)[0]
    decision = B.D.stamp(g["decision_at"], "decision")
    book_tip = B.D.stamp(g["tip_at"], "book")
    official = book_tip - timedelta(minutes=10)
    shots = {g["game"]: (decision, {"event_start_time": book_tip.isoformat()}, {})}
    base = dict(target_date=g["day"], game_tag=g["game"], snapshot_id="one", combo_id="1",
                tip_off=official.isoformat(), tip_source="official_schedule")
    legs = [dict(player=r["player"], market=B.MARKET[r["stat"]], line=3) for r in g["rows"][:2]]
    at = (decision - timedelta(seconds=1)).isoformat()
    source = [dict(base, row_type="sgm_obs", legs=legs),
              dict(base, row_type="sgm_price_obs", legs=2, captured_at=at, requested_at=at,
                   sportsbet_sgm_price=2.3, status="ok")]
    rows, _ = N.quote_rows(source, shots, {g["game"]: official})
    assert rows[0]["tip_at"] == book_tip.isoformat()
    for wrong in ({}, {g["game"]: book_tip}, {g["game"]: decision}):
        with pytest.raises(ValueError):
            N.quote_rows(source, shots, wrong)
    book_rows = [dict(r, tip_off=book_tip.isoformat(), tip_source="sportsbet_event_start") for r in source]
    with pytest.raises(ValueError):
        N.quote_rows(book_rows, shots, {g["game"]: decision})
    for row in source:
        row["tip_off"] = decision.isoformat()
    with pytest.raises(ValueError):
        N.quote_rows(source, shots, {g["game"]: decision})


def test_i493_only_calls_the_two_bankers(monkeypatch):
    items = games(30)
    orig = B.slips
    seen = set()

    def banker(g, arm, w, factors):
        seen.add(arm)
        assert arm in ("banker_old", "i493")
        return orig(g, arm, w, factors)

    monkeypatch.setattr(B, "slips", banker)
    result = B.evaluation(items, [], {}, book_for(items), frozen={})
    assert set(result["arms"]) == {"i493"} and seen == {"banker_old", "i493"}


def test_i493_archived_m3_only_fills_identical_pregame_market():
    g = games(1)[0]
    row = dict(date=g["day"], game=g["game"], decision_at=g["decision_at"], player="P", team="A",
               stat="PTS", line="3.0", inputs_asof="2026-10-20T20:59:00+11:00", price="1.4",
               player_id="7", why="no_archived_m3_or_id", p_s4="", p_ms4="", outcome="void")
    old = dict(row, p_s4=".8", p_ms4=str(model.ms2_prob("PTS", 1.4, .8)), player_id="", outcome="hit")
    B.restore_dev_m3([row], [old])
    assert row["why"] == "" and row["p_s4"] == ".8" and row["outcome"] == "void" and row["player_id"] == "7"
    B.restore_dev_m3([row], [old])
    for change in ({"price": "1.41"}, {"player_id": "8"}, {"p_s4": ".7"},
                   {"inputs_asof": g["decision_at"]}, {"decision_at": g["tip_at"]}):
        with pytest.raises(ValueError):
            B.restore_dev_m3([row], [dict(old, **change)])
    with pytest.raises(ValueError):
        B.restore_dev_m3([row], [old, old])


def test_i493_confirm_requires_explicit_open_registration_and_approval(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(B.D, "open_december", lambda *args, **kw: calls.append("open"))
    base = ["i493-confirm", "--out", str(tmp_path / "out"), "--dev-m3", str(tmp_path / "missing")]
    flags = ["--open-december-once", "--registration", str(tmp_path / "reg"),
             "--registration-sha", "a" * 64, "--approval", "synthetic"]
    for omitted in ("--open-december-once", "--approval", "--registration-sha", "--registration"):
        args = flags.copy()
        i = args.index(omitted)
        del args[i:i + (1 if omitted == "--open-december-once" else 2)]
        with pytest.raises(SystemExit):
            B.i493_main(base + args)
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2027, 1, 2, 23, 59, tzinfo=tz)

    monkeypatch.setattr(B, "datetime", Clock)
    with pytest.raises(B.D.DecemberLocked):
        B.i493_main(base + flags)
    assert calls == [] and not (tmp_path / "out").exists()


def test_latest_legacy_response_without_request_time_cannot_supply_a_price():
    import native_b as N
    g = games(1)[0]
    decision, tip = (B.D.stamp(g[k], k) for k in ("decision_at", "tip_at"))
    earlier = (decision - timedelta(minutes=5)).isoformat()
    newer = (decision - timedelta(seconds=1)).isoformat()
    base = dict(target_date=g["day"], game_tag=g["game"], tip_off=g["tip_at"], snapshot_id="1", combo_id="c")
    legs = [dict(player=r["player"], market=B.MARKET[r["stat"]], line=3) for r in g["rows"][:2]]
    identity = dict(base, row_type="sgm_obs", legs=legs)
    real = dict(base, row_type="sgm_price_obs", legs=2, captured_at=earlier, requested_at=earlier,
                status="ok", sportsbet_sgm_price=2.2)
    legacy = dict(real, captured_at=newer)
    del legacy["requested_at"]
    shots = {g["game"]: (decision, {"event_start_time": g["tip_at"]}, {})}
    rows, audit = N.quote_rows([identity, real, legacy], shots)
    assert audit["no_request_time"] == 1
    quotes = [(B.D.stamp(r["quoted_at"], "q").timestamp(), tip.timestamp(), r["status"], r["sgm_price"]) for r in rows]
    assert B.before_quote(quotes[:1], decision.timestamp(), tip.timestamp()) == 2.2
    assert B.before_quote(quotes, decision.timestamp(), tip.timestamp()) is None
    with pytest.raises(ValueError, match="response before"):
        N.quote_rows([identity, dict(real, requested_at=newer)], shots)


def test_i493_reuses_whole_game_fallback_even_for_a_nonselected_line(monkeypatch):
    from nba_engine import new_base
    g = games(1)[0]
    rows = g["rows"]
    all_legs = [r["leg"] for r in rows]
    for r in rows:
        r["leg"].player_id = r["player_id"]
        r["leg"].live_formula = "m3"
        r["leg"].p_new_base = .999  # pre-existing snapshot value must not survive a failed reconstruction
    g.update(required={l.player_id: l.team for l in all_legs}, all_legs=all_legs,
             package={"meta": {"history_date_to": "10/19/2026"}}, rows=rows[:2])
    monkeypatch.setattr(B.forecast.F, "game_context", lambda *a, **kw: {})
    pmf = np.array([.1, .1, .1, .7])
    monkeypatch.setattr(new_base, "game_probabilities", lambda *a, **kw: (
        {l.player_id: {l.stat: pmf} for l in all_legs}, {}, None, "frozen"))
    assert B.i493_overlay(g, {"A": 1, "B": 2})
    assert all(r["i493"] == model.ms2_prob(r["stat"], r["price"], .7) for r in g["rows"])
    complete = new_base.game_probabilities
    probs = complete()[0]
    outside = all_legs[-1].player_id
    monkeypatch.setattr(new_base, "game_probabilities", lambda *a, **kw: (
        {pid: v for pid, v in probs.items() if pid != outside}, {outside: "history_lt5"}, None, "frozen"))
    assert not B.i493_overlay(g, {"A": 1, "B": 2})
    assert all(r["i493"] == r["old"] for r in g["rows"])
    monkeypatch.setattr(new_base, "game_probabilities", complete)
    all_legs[-1].line = 4
    assert not B.i493_overlay(g, {"A": 1, "B": 2})
    assert all(r["i493"] == r["old"] for r in g["rows"])


@pytest.mark.parametrize("n,priced,days,pending,identical,passes", [
    (125, 100, 15, False, False, True), (126, 100, 15, False, False, False),
    (120, 99, 15, False, False, False), (125, 100, 14, False, False, False),
    (125, 100, 15, True, False, False), (125, 100, 15, False, True, False),
])
def test_i493_confirmation_thresholds(monkeypatch, n, priced, days, pending, identical, passes):
    # Only artificial November dates. The first case hits all three sample boundaries exactly.
    g = games(1)[0]
    gameset = [dict(g, day=str(date(2026, 11, 5) + timedelta(days=i % days)), i=i) for i in range(n)]
    if pending:
        g["rows"][0]["state"] = "pending"

    def card(game, combo, arm, factors, book):
        state = "win" if arm == "i493" or identical else "one_miss"
        available = game["i"] < priced
        return dict(id=state, state=state, p=.55, price=2.2 if available else None, ratio=.95,
                    money=B.S._money(state, 2.2) if available else None)

    monkeypatch.setattr(B, "slips", lambda *args: [])
    monkeypatch.setattr(B, "ticket", card)
    arm = B.evaluation(gameset, [], {}, {}, frozen={})["arms"]["i493"]
    assert arm["passed"] is passes
    assert arm["vs"]["banker_old"]["plain"]["n"] == priced


@pytest.mark.parametrize("interrupt", [False, True])
def test_i493_registration_replay_and_shared_once_only_claim(tmp_path, monkeypatch, interrupt):
    import json, native_b
    from nba_daily_auto import nba_market_ledger

    ledger_root = tmp_path / "market"
    ledger = ledger_root / "ledger"
    ledger.mkdir(parents=True)
    m3 = tmp_path / "dev.csv"
    m3.write_text("October/November fixture")
    reg, out, lock = [tmp_path / name for name in ("rehearsal.json", "final.json", "shared.lock")]
    monkeypatch.setattr(B, "DEV_M3_SHA", B.sha(m3))
    monkeypatch.setattr(nba_market_ledger, "read_root", lambda: ledger_root)
    monkeypatch.setattr(B.D, "record_path", lambda: lock)
    monkeypatch.setattr(B, "confirmation_ready", lambda now: None)
    calls = []

    def report(files, analysis, window, directory, dev_m3=None):
        if window == "dev":
            assert all(d < B.D.DEC and d not in B.D.HOLDOUT for d in files)
            assert dev_m3 != m3 and B.sha(dev_m3) == B.sha(m3)
        else:
            assert lock.is_file() and B.forecast.CONFIRM_OPEN.get() and dev_m3 is None
            assert list(files) == list(native_b.paths(ledger, "confirm"))
            assert min(files) == "2026-12-08" and max(files) == "2026-12-31" and len(files) == 24
            assert all(p.parent != ledger for p in files.values())
            assert files["2026-12-08"].read_text() == "synthetic fixture"
            if interrupt:
                raise ValueError("simulated interruption")
        calls.append(window)
        return {"window": window}

    monkeypatch.setattr(B, "i493_report", report)
    base = ["--dev-m3", str(m3)]
    B.i493_main(["i493-dev", *base, "--out", str(reg)])
    good = reg.read_bytes()
    (ledger / "2026-12-08.jsonl").write_text("synthetic fixture")
    confirm = ["i493-confirm", *base, "--out", str(out), "--open-december-once",
               "--approval", "test only", "--registration", str(reg), "--registration-sha"]
    reg.write_text("{}")
    with pytest.raises(B.D.DecemberLocked, match="digest"):
        B.i493_main(confirm + ["0" * 64])
    with pytest.raises(B.D.DecemberLocked, match="reproduced"):
        B.i493_main(confirm + [B.sha(reg)])
    assert not lock.exists() and not out.exists()
    reg.write_bytes(good)
    if interrupt:
        with pytest.raises(ValueError, match="simulated interruption"):
            B.i493_main(confirm + [B.sha(reg)])
        assert not out.exists()
    else:
        B.i493_main(confirm + [B.sha(reg)])
        assert json.loads(out.read_text())["registration_sha"] == B.sha(reg)
    assert lock.exists() and not B.forecast.CONFIRM_OPEN.get()
    count = len(calls)
    with pytest.raises(B.D.DecemberLocked):
        B.i493_main(confirm + [B.sha(reg)])
    assert len(calls) == count


def test_native_calendar_cannot_lose_a_day_with_published_legs(tmp_path, monkeypatch):
    import native_b as N
    import json

    g = games(1)[0]
    day = g["day"]
    ledger = tmp_path / (day + ".jsonl")
    row = dict(row_type="model_obs", game_tag=g["game"], target_date=day,
               snapshot_created_at=g["decision_at"], snapshot_role="production")
    monkeypatch.setattr(B, "published_sheets", lambda *args: {})
    ledger.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="published"):
        N.project({day: ledger}, tmp_path, "dev", tmp_path / "legs", tmp_path / "quotes")
    # A refresh on a day without a 21:00 card is not a missing production sheet.
    ledger.write_text(json.dumps(dict(row, snapshot_role="final_refresh")))
    N.project({day: ledger}, tmp_path, "dev", tmp_path / "legs", tmp_path / "quotes")


def test_i493_dev_never_hashes_a_daily_ledger_as_the_m3_archive(tmp_path, monkeypatch):
    from nba_daily_auto import nba_market_ledger
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    source = ledger / "2026-12-08.jsonl"
    source.write_text("sentinel")
    alias = tmp_path / "dev.csv"
    alias.symlink_to(source)
    monkeypatch.setattr(nba_market_ledger, "read_root", lambda: tmp_path)
    real = Path.read_bytes

    def guarded(path):
        if path.resolve() == source:
            pytest.fail("read December before the shared opening")
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    with pytest.raises(ValueError, match="outside"):
        B.i493_main(["i493-dev", "--dev-m3", str(alias), "--out", str(tmp_path / "dev.json")])


@pytest.mark.parametrize("reference_price,passes", [(4.0, True), (4.01, False)])
def test_i493_more_wins_still_requires_nonnegative_plain_lower_bound(monkeypatch, reference_price, passes):
    g = games(1)[0]
    items = [dict(g, day=str(date(2026, 11, 5) + timedelta(days=i // 8)), i=i) for i in range(120)]

    def card(game, combo, arm, factors, book):
        candidate = arm == "i493"
        won = game["i"] % 4 < (2 if candidate else 1)
        state, price = ("win" if won else "loss"), (2.0 if candidate else reference_price)
        return dict(id=arm, state=state, price=price, p=.5, ratio=1, money=B.S._money(state, price))

    monkeypatch.setattr(B, "slips", lambda *args: [])
    monkeypatch.setattr(B, "ticket", card)
    arm = B.evaluation(items, [], {}, {}, frozen={})["arms"]["i493"]
    comparison = arm["vs"]["banker_old"]
    assert comparison["hit"]["ci_family"] == [.25, .25]
    assert comparison["plain"]["ci_family"][0] == pytest.approx((4.0 - reference_price) / 4)
    assert arm["passed"] is passes


def test_quote_window_includes_90_minutes_but_excludes_the_decision_instant():
    decision, tip = 5400, 9000
    rows = [(-.001, tip, "ok", 3), (0, tip, "ok", 2), (decision, tip, "ok", 4)]
    assert B.before_quote(rows, decision, tip) == 2
    assert B.before_quote([rows[0], rows[-1]], decision, tip) is None
