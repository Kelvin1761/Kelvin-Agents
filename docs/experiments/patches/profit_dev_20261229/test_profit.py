"""Small synthetic fixtures. No production directory or DB is needed."""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

import evaluate as ev
import sources as src


def test_embargo_before_open(tmp_path):
    for day in ("2026-10-29", "2026-10-30", "2026-11-03", "2026-11-20", "2026-12-01"):
        (tmp_path / (day + ".jsonl")).write_text("must never parse")
    assert src.nba(tmp_path, Counter()) == []
    assert not src.allowed("tennis", "2026-11-16")
    assert src.allowed("tennis", "2026-11-17")


def nba_fixture():
    d = "2026-11-26"
    base = dict(
        target_date=d,
        game_tag="X_Y",
        player="A",
        market="pts",
        tip_off=d + "T01:00:00Z",
        recorded_at=d + "T00:05:00Z",
        post_tip=False,
        late_write=False,
        tip_unknown=False,
        side="over",
    )
    q = dict(
        base,
        row_type="price_obs",
        line=11,
        ou_line=10.5,
        price=1.9,
        complement_price=1.9,
        sportsbet_event_id=1,
        price_source="ou_two_way",
        captured_at=d + "T00:00:00Z",
    )
    m = dict(
        base,
        row_type="model_obs",
        snapshot_role="production",
        snapshot_id="first",
        snapshot_created_at=base["recorded_at"],
        odds_captured_at=q["captured_at"],
        line=11,
        p_final=0.6,
    )
    s = dict(base, row_type="settlement", actual=12, line=11, y=1, outcome="hit", settled_at=d + "T04:00:00Z")
    later = dict(q, price=1.8, captured_at=d + "T00:50:00Z", recorded_at=d + "T00:50:00Z")
    return [q, m, s, later]


def nb(rows):
    return src.nba_day("2026-11-26", rows, Counter())


def test_nba_timing_conflicts_and_reruns():
    q, m, s, c = nba_fixture()
    (r,) = nb([q, m, s, c])
    assert r.price == 1.9 and r.close == 1.8 and r.y == 1
    assert nb([s, c, m, q, m, q, s]) == [r]
    assert nb([q, m, s, dict(c, captured_at=q["tip_off"])])[0].close is None
    assert not nb([dict(q, captured_at=c["captured_at"]), m, s])
    assert not nb([q, dict(q, price=2), m, s])
    assert nb([q, m, s, dict(s, actual=5, y=0, outcome="miss")])[0].y is None
    assert nb([q, m])[0].y is None
    assert not nb([q, m, s, dict(m, row_type="no_prediction")])
    assert not nb([q, dict(m, recorded_at=q["tip_off"]), s])


def test_first_prop_and_same_book_response():
    t = "2026-11-18T00:00:00Z"
    a = dict(
        id=1,
        match_id=1,
        event_id="e",
        bookmaker="Sportsbet",
        source_provider="sportsbet",
        market_key="set_1_winner",
        market_name="Set 1 Winner",
        selection_name="Alpha",
        line=None,
        raw_response_id=3,
        fetched_at=t,
        created_at=t,
        odds=1.9,
    )
    b = dict(a, id=2, selection_name="Beta", odds=2)
    meta = dict(a_name="Alpha", b_name="Beta")
    calc = lambda rows, quote=a: src.tennis_entry(rows, quote, "first_set_winner", meta)
    assert calc([b, a]) == (1.9, 2, "Beta")
    assert calc([dict(b, bookmaker="Else"), a]) is None
    assert calc([a, dict(b, raw_response_id=4)]) is None
    assert calc([a, b, dict(b, id=3, odds=1.5)]) is None
    late = dict(a, id=4, raw_response_id=5)
    assert calc([a, b, late, dict(b, id=5, raw_response_id=5)], late) is None
    assert calc([dict(a, odds=0), b]) is None


def row(day, y=1, **kw):
    t = datetime(2026, 11, day, tzinfo=timezone.utc)
    data = dict(
        day=t.date().isoformat(),
        event=str(day),
        market="points",
        book="A",
        side="over",
        price=1.9,
        other=1.9,
        p=0.8,
        at=t,
        quote_at=t,
        tip=t + timedelta(hours=2),
        y=y,
        settled=t + timedelta(hours=6),
        close=None,
        close_other=None,
        close_at=None,
        selected=True,
    )
    return src.Row(**(data | kw))


def test_walk_uses_only_prior_known_results_and_keeps_pending():
    data = [row(i) for i in range(17, 24)]
    data[0] = row(17, settled=data[5].at)
    scored = ev.walk(data)
    assert scored[0][0].day == data[6].day
    assert scored[0][1] == 1
    assert ev.walk(data[:-1] + [row(23, 0, close=1.01, close_other=5)])[0][1] == 1
    assert ev.walk(data[:-1] + [row(23, None)])[0][1] == 1
    assert ev.walk(list(reversed(data))) == scored


def test_day_intervals_power_and_paired_close():
    r = [row(17), row(18, 0, close=1.8, close_other=2.1, close_at=row(18).tip - timedelta(minutes=1))]
    g = ev.summary([(x, 0.5) for x in r])
    assert g["n"] == 2 and g["close_n"] == 1
    assert g["roi"]["delta"] == pytest.approx(-0.05)
    assert g["vig_cost"]["delta"] + g["outcome_vs_market"]["delta"] == pytest.approx(-0.05)
    assert g["clv_fair"]["ci95"] is None
    assert ev.power(1.9, 0.03) == 7839 and ev.power(1.9, 0.05) == 2819


def test_receipt_rejects_live_earlier_start_mismatched_names_and_missing_quote():
    when = row(18).at
    a = {
        "market_key": "set_1_winner",
        "market_name": "Set 1 Winner",
        "selection_name": "Alpha",
        "line": None,
        "odds": 1.9,
    }
    b = dict(a, selection_name="Beta", odds=2.1)
    snap = dict(bookmaker="Sportsbet", event_id="123", source_provider="sportsbet", fetched_at=when.isoformat())
    meta = dict(a_name="Alpha", b_name="Beta")
    body = dict(
        bookmaker="Sportsbet",
        event_id="123",
        player_a_name="Alpha",
        player_b_name="Beta",
        start_time_utc=row(18).tip.isoformat(),
        raw={"event": {"status": "ACTIVE"}},
        markets=[dict(market_key=a["market_key"], market_name=a["market_name"], selections=[a, b])],
    )
    assert src.prop_receipt_ok(body, snap, meta, [a, b], when)
    for change in (
        {"raw": {"event": {"status": "LIVE"}}},
        {"start_time_utc": when.isoformat()},
        {"player_b_name": "Gamma"},
        {"event_id": "999"},
        {"markets": []},
        {"raw": {"event": {"status": "SUSPENDED"}}},
    ):
        assert not src.prop_receipt_ok(body | change, snap, meta, [a, b], when)
    assert not src.prop_receipt_ok(body, snap, meta, [a, b], row(18).tip)


def test_unlisting_after_decision_and_superseded_receipt():
    assert src.fixture_ok("NOT_LISTED", "ACTIVE")
    assert not src.fixture_ok("ACTIVE", "NOT_LISTED")
    assert not src.fixture_ok("DISPUTED", "ACTIVE")
    t = row(18).at
    q = {"source_provider": "sportsbet", "bookmaker": "Sportsbet", "raw_response_id": 1, "event_id": "123"}
    marks = [
        dict(q, captured_at=t.isoformat(), listed=1),
        dict(q, captured_at=(t + timedelta(minutes=1)).isoformat(), raw_response_id=2, listed=0),
    ]
    assert src.quote_current(marks, q, t)
    assert not src.quote_current(marks, q, t + timedelta(minutes=1))
    assert src.quote_current([], q, t)  # old schema: last observation, execution unverified


def test_cluster_refit_uncertainty_uses_whole_days():
    history = [row(17)] * 10 + [row(18, 0)] * 10
    result = ev.fit_weight(history)
    assert result["weight"] == 0
    assert result["ci95"] == [0, 1]
    assert result == ev.fit_weight(list(reversed(history)))


def test_nba_cannot_use_odds_observed_after_model_freeze_or_file_mtime():
    q, m, s, c = nba_fixture()
    assert not nb([q, dict(m, snapshot_created_at="2026-11-25T23:59:00Z"), s, c])
    assert not nb([dict(q, capture_source="file_mtime"), m, s, c])


def test_tennis_opponent_cannot_be_from_a_later_first_page():
    a = dict(
        id=2,
        match_id=1,
        event_id="e",
        bookmaker="B",
        source_provider="sportsbet",
        market_key="set_1_winner",
        market_name="Set 1 Winner",
        selection_name="A",
        line=None,
        raw_response_id=2,
        fetched_at="2026-11-18T00:03:00Z",
        odds=1.8,
    )
    b = dict(a, id=3, selection_name="B", odds=2)
    old = dict(b, id=1, raw_response_id=1)
    assert src.tennis_entry([old, a, b], a, "first_set_winner", dict(a_name="A", b_name="B")) is None


def test_common_close_breakdown_matches_same_rows():
    a = row(18, 0, close=1.8, close_other=2.1, close_at=row(18).tip - timedelta(minutes=3))
    b = row(19, 1)
    result = ev.cohort([(a, 0.5), (b, 0.5)])
    assert result["breakdown"]["book"]["A"]["n"] == 2
    joint = result["common_breakdown"]["book"]["A"]
    assert joint["n"] == joint["close_n"] == 1
    assert joint["roi"]["delta"] == -1


def test_tennis_reader_indexed_readonly_and_result_conflict(tmp_path, monkeypatch):
    """Go through production storage formats, two price tables, SQL consensus and the readonly CLI adapter."""
    import json
    import sqlite3
    from tennis_wc.store.migrations import init_db
    from tennis_wc.store.db import get_connection
    from tennis_wc.sources.ingest_odds import _insert_market_odds
    from tennis_wc.sources.betfair_prices import SCHEMA

    db = tmp_path / "tennis.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    init_db()
    at = "2026-11-18T07:00:00Z"
    tip = "2026-11-18T12:00:00Z"
    settled = "2026-11-18T14:00:00Z"
    m = dict(
        id=1,
        provider_match_id="sportsbet-321",
        market_event_id="321",
        match_date=at[:10],
        player_a_id=1,
        player_b_id=2,
        fixture_status="ACTIVE",
        start_time_utc=tip,
    )
    with get_connection() as c:
        for ddl in SCHEMA:
            c.execute(ddl)
        c.executemany(
            "insert into players(id,name,tour,source_provider,created_at,updated_at) values (?,?,'ATP','sportsbet',?,?)",
            [(1, "Alpha", at, at), (2, "Beta", at, at)],
        )
        c.execute(
            """insert into matches(id,provider_match_id,market_event_id,tour,match_date,tournament_id,player_a_id,
                  player_b_id,round,source_provider,fixture_status,start_time_utc,created_at,updated_at)
                  values (1,'sportsbet-321','321','ATP',?,1,1,2,'R1','sportsbet','NOT_LISTED',?,?,?)""",
            (at[:10], tip, at, at),
        )
        for raw_id, t, table, price in [
            (1, at, "market_odds_snapshots", 1.9),
            (2, "2026-11-18T11:59:00Z", "preclose_market_odds_snapshots", 1.8),
            (3, tip, "preclose_market_odds_snapshots", 8.0),
        ]:
            mk = dict(
                market_key="set_1_winner",
                market_name="Set 1 Winner",
                selections=[dict(selection_name="Alpha", odds=price), dict(selection_name="Beta", odds=2.0)],
            )
            body = dict(
                event_id="321",
                bookmaker="Sportsbet",
                player_a_name="Alpha",
                player_b_name="Beta",
                markets=[mk],
                start_time_utc=tip,
                timestamp=t,
            )
            c.execute(
                """insert into raw_api_responses(id,provider_name,endpoint,request_url_hash,request_params_json,
                      response_json,status_code,fetched_at,created_at) values (?,'sportsbet','/event-odds','','{"event_id":"321"}',?,200,?,?)""",
                (raw_id, json.dumps(body), t, t),
            )
            _insert_market_odds(c, body, 1, "sportsbet", raw_id, t, table=table)
        q = dict(c.execute("select * from market_odds_snapshots where id=1").fetchone())
        proof = json.dumps(dict(version=1, fixture=m, priced_at=at, quote_status="OBSERVED", quote=q))
        c.execute(
            """insert into prop_tracker(prop_key,match_id,match_date,match_label,market_key,line,selection,
            subject_player_id,decimal_odds,model_prob_raw,market_prob_fair,stake_units,result_status,recorded_at,
            updated_at,settled_at,feed_market_key,feed_market_name,feed_selection_name,is_point_in_time,pricing_evidence_json,priced_at)
            values ('1|first_set_winner_1|Alpha',1,?,'Alpha vs Beta','first_set_winner_1',.5,'Alpha',1,1.9,.6,?,1,
            'WON',?,?,?,'set_1_winner','Set 1 Winner','Alpha',1,?,?)""",
            (at[:10], src.devig(1.9, 2), at, at, settled, proof, at),
        )
        c.execute(
            "insert into match_results(match_id,winner_player_id,source_provider,created_at) values (1,1,'sportsbet',?)",
            (settled,),
        )
    (a,) = src.tennis(db, Counter())
    assert a.price == 1.9 and a.close == 1.8 and a.y == 1
    assert src.tennis(db, Counter()) == [a]
    with src.open_ro(str(db)) as c:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            c.execute("delete from prop_tracker")

        class Indexed:
            def execute(self, sql, params=()):
                plans = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql, params)]
                assert not any(p.startswith("SCAN ") and p != "SCAN sqlite_master" for p in plans), (sql, plans)
                return c.execute(sql, params)

        checked = Indexed()
        src.exchange_inventory(checked, Counter())
        assert src.tennis_read(checked, Counter(), src.PropReceipts(checked)) == [a]
    with get_connection() as c:
        c.execute(
            "insert into match_results(match_id,winner_player_id,source_provider,created_at) values (1,2,'second',?)",
            (settled,),
        )
    (conflict,) = src.tennis(db, Counter())
    assert conflict.price == 1.9 and conflict.y is None
    with get_connection() as c:
        for table in ("betfair_markets", "preclose_market_odds_snapshots", "market_captures", "featured_picks"):
            c.execute(f"DROP TABLE {table}")
    counts = Counter()
    (older,) = src.tennis(db, counts)
    assert older.price == 1.9 and older.close is None and not older.selected
    assert counts["missing_table|betfair_markets"] == 1
    with get_connection() as c:
        broken = json.loads(proof)
        broken["features"] = ["bad evidence"]
        c.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(broken),))
    assert src.tennis(db, Counter()) == []


def test_family_gate_power_requires_more_bets():
    assert ev.power(1.9, 0.03, alpha=0.0125) > ev.power(1.9, 0.03)


def test_nba_conflicting_nominations_do_not_create_two_bets():
    q, m, s, c = nba_fixture()
    select = dict(m, row_type="selection_obs")
    f = dict(player="A", market="pts", ou_line=10.5, side="over", price=1.9, other_price=1.9, p_model=0.6)
    g = dict(f, side="under", p_model=0.4)

    def picked(x):
        return dict(select, diagnostics={"featured": x})

    assert nb([q, m, s, c, picked(f), picked(f)])[0].selected
    assert not nb([q, m, s, c, picked(f), picked(g)])[0].selected
    broken = dict(q, market=None)
    assert nb([broken, m, s, c]) == []


def test_primary_and_incremental_gate_need_a_real_bet_and_favourable_intervals():
    data = [row(i, y=i % 2, price=1.9, p=0.5) for i in range(17, 29)]
    result = ev.analyse(data, Counter(), "tennis")
    assert result["groups"]["positive_blend"]["all"]["n"] == 0
    assert result["passes_development_gates"] is False
    assert result["groups"]["positive_blend"]["all"].get("roi") is None


def test_exchange_first_bad_price_cannot_be_replaced():
    import sqlite3
    from tennis_wc.sources.betfair_prices import SCHEMA

    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    for ddl in SCHEMA:
        c.execute(ddl)
    t = row(18).at
    for mid, flag in [("live", 1), ("ok", 0)]:
        c.execute(
            "insert into betfair_markets values(?,?,?,?,?,?,?,?,?)",
            (mid, "A vs B", "ATP", row(18).tip.isoformat(), "A", "B", 1, 2, t.isoformat()),
        )
        for dt, live in [(t, flag), (t + timedelta(minutes=3), 0)]:
            c.execute(
                """insert into betfair_price_snapshots(market_id,fetched_at,last_seen_at,status,in_play,
                        a_back,a_lay,b_back,b_lay,delayed) values (?,?,?,'OPEN',?,1.9,2,1.9,2,1)""",
                (mid, dt.isoformat(), dt.isoformat(), live),
            )
    counts = Counter()
    src.exchange_inventory(c, counts)
    assert counts["listed_exchange|2026-11-18|match_winner|Betfair"] == 2
    assert counts["later_exchange_pair|2026-11-18|match_winner|Betfair"] == 1


def test_extra_information_baseline_absorbs_market_only_recalibration():
    # Identical market/model disagreement cannot identify a third coefficient.
    history = [row(17 + i % 5, i % 2, p=0.5) for i in range(40)]
    with pytest.raises(ev.InputError):
        ev.residual_fit(history)
    history = []
    for i in range(5):
        for q in (0.3, 0.5, 0.7):
            for p in (0.35, 0.65):
                history.extend(row(17 + i, j < 10 * q, p=p, price=1 / q, other=1 / (1 - q)) for j in range(10))
    coef, reference = ev.residual_fit(history)
    assert abs(coef[2]) < 1e-6
    assert coef[:2] == pytest.approx(reference, abs=1e-6)


def test_same_day_pick_comparison_excludes_unmatched_days():
    rows = [(row(17, 0, selected=True), 0), (row(17, 1, selected=False), 0), (row(18, 1), 0)]
    s = ev.selection_difference(rows)
    assert s["extra_overprediction"]["delta"] == pytest.approx(1)
    assert s["extra_overprediction"]["days"] == 1


def test_nba_first_native_two_way_model_survives_retry_and_timezone_change():
    q, m, s, c = nba_fixture()
    first = dict(m, row_type="ou_model_obs", line=q["ou_line"], p_final=0.35)
    later = dict(
        first,
        snapshot_id="retry",
        p_final=0.85,
        recorded_at="2026-11-26T00:10:00Z",
        snapshot_created_at="2026-11-26T00:10:00Z",
    )
    first["snapshot_created_at"] = "2026-11-26T11:05:00+11:00"
    morning = dict(later, snapshot_id="refresh", snapshot_role="final_refresh")
    (r,) = nb([morning, later, q, m, s, c, first])
    assert r.side == "under" and r.p == pytest.approx(0.65)
    assert r.y == 0 and r.close == 1.9
    # The first formal snapshot does not contain a model: a later retry cannot fill it.
    missing = dict(m, row_type="model_missing", snapshot_id="missing", snapshot_created_at=q["captured_at"])
    assert nb([missing, q, m, s, later]) == []
