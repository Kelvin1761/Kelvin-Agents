"""Synthetic markets only. No production roots, external disk or network."""
from datetime import date
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_game_lines_20270102 import inventory as inv


DAY, TAG = "2026-11-15", "BOS_LAL"
CAP = "2026-11-14 21:02:30"
AT = inv._aware("2026-11-14T21:05:00+11:00")
TIP = "2026-11-15T12:00:00+11:00"


def quote():
    return dict(source="Sportsbet_Extractor", sportsbet_event_id=123, target_analysis_date=DAY,
                event_local_date=DAY, event_start_time=TIP, away_team="BOS", home_team="LAL",
                matchup="BOS @ LAL", extraction_time=CAP, game_lines={"spread_away": "+0.0"})


def test_normal_pickem_missing_and_repeated_capture():
    q = quote()
    assert inv.lines(q, DAY, TAG, AT) == inv.lines(q, DAY, TAG, AT) == (0., None)
    assert inv.lines(dict(q, game_lines={}), DAY, TAG, AT) == (None, None)
    assert inv.lines(dict(q, game_lines={"spread_away": "nan"}), DAY, TAG, AT) == (None, None)


@pytest.mark.parametrize("changes", [
    {"event_start_time": None}, {"extraction_time": None}, {"away_team": "CHI"},
    {"event_local_date": "2026-11-16"}, {"target_analysis_date": "2026-11-16"},
    {"matchup": "LAL @ BOS"}, {"sportsbet_event_id": None},
    {"extraction_time": "2026-11-14 21:05:01"},
    {"captured_at_utc": "2026-11-14T01:02:30Z"},
    {"extraction_time": TIP},
])
def test_missing_clock_identity_conflict_or_late_quote(changes):
    assert inv.lines(dict(quote(), **changes), DAY, TAG, AT) == (None, None)


def test_decision_inclusive_tip_exclusive_and_time_zone():
    q = dict(quote(), extraction_time=AT.isoformat(), captured_at_utc="2026-11-14T10:05:00Z")
    assert inv.lines(q, DAY, TAG, AT)[0] == 0.
    assert inv.lines(q, DAY, TAG, inv._aware(TIP)) == (None, None)
    assert inv.lines(dict(quote(), extraction_time=TIP), DAY, TAG) == (None, None)


def test_full_game_total_requires_matching_open_sides_and_own_clock():
    sides = [dict(name=side, line="221.5", price=1.9) for side in ("Over", "Under")]
    market = dict(market="Total Points", selections=sides)
    def total(rows, clock=AT.isoformat()):
        return inv.lines(dict(quote(), research_markets=dict(game_totals=rows, captured_at=clock)),
                         DAY, TAG, AT)[1]
    assert total([market]) == 221.5
    assert total([market], TIP) is None
    assert total([dict(market, market="1st Half Total Points")]) is None
    assert total([dict(market, selections=sides[:1])]) is None
    assert total([dict(market, selections=[sides[0], dict(sides[1], line=222.5)])]) is None
    assert total([dict(market, selections=[sides[0], dict(sides[1], price=1)])]) is None


def test_blocked_days_and_candidate_rows_are_not_opened(tmp_path):
    for d in ["2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03", "2026-12-01"]:
        p = tmp_path / (d + " NBA Analysis")
        p.mkdir()
        (p / "Sportsbet_Odds_BOS_LAL.json").write_text("must never be read")
    assert not list(inv.meetings([tmp_path]))
    assert inv.us_eligible(date(2026, 11, 14))
    assert not inv.us_eligible(date(2026, 10, 28))
    assert not inv.us_eligible(date(2026, 11, 30))


def test_first_publication_selected_before_missing_or_changed_lines():
    rows = [(AT, "a", None), (AT, "a", None), (inv._aware("2026-11-14T21:45:00+11:00"), "b", 9.)]
    assert inv.first_publication(rows) == (AT, "a", None)
    assert inv.first_publication(rows + [(AT, "c", 2.)]) is None
    assert inv.first_publication(rows + [(AT, "a", 2.)]) is None


def test_source_clocks_disagree_at_decision_and_legacy_shape():
    # A legacy wall clock and UTC receipt can straddle the decision within one second.
    q = dict(quote(), extraction_time="2026-11-14T21:05:00.500+11:00",
             captured_at_utc="2026-11-14T10:05:00.000Z")
    assert inv.lines(q, DAY, TAG, AT) == (None, None)
    for value in (True, "++2.5", "2+5"):
        assert inv.lines(dict(quote(), game_lines={"spread_away": value}), DAY, TAG)[0] is None


def test_empty_and_excluded_decisions_never_count_a_later_quote(tmp_path):
    import json
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    row = dict(target_date=DAY, game_tag=TAG, row_type="model_obs", odds_captured_at=AT.isoformat(),
               recorded_at=AT.isoformat(), snapshot_created_at=AT.isoformat(), tip_off=TIP, tip_source="official_schedule",
               tip_unknown=False, late_write=False, post_tip=False, snapshot_id="first",
               snapshot_role="production")
    (ledger / f"{DAY}.jsonl").write_text(json.dumps(row) + "\n")
    before = inv.ledger_day(ledger, DAY)
    assert before[0][TAG] == (AT, "first", (AT, inv._aware(TIP)))
    with (ledger / f"{DAY}.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    assert inv.ledger_day(ledger, DAY) == before
    with (ledger / f"{DAY}.jsonl").open("a") as f:
        f.write(json.dumps(dict(target_date=DAY, game_tag=TAG, row_type="no_prediction")) + "\n")
    assert not inv.ledger_day(ledger, DAY)[0]


def test_espn_keeps_sides_and_book_together():
    spread = {"pointSpread": {"home": {"open": {"line": "-3"}}, "away": {"open": {"line": "+3"}}}}
    total = {"total": {"over": {"open": {"line": "o233"}}, "under": {"open": {"line": "u233"}}}}
    assert "open_both" in inv.espn_fields([dict(spread, **total)])[0]
    assert "open_both" not in inv.espn_fields([spread, total])[0]
    total["total"]["under"]["open"]["line"] = "o233"
    assert "open_total" not in inv.espn_fields([total])[0]
    assert inv.espn_fields([]) == (set(), set())


def test_design_power_uses_only_prior_day_warmup_and_handles_empty_arms(tmp_path, monkeypatch):
    import csv
    from datetime import timedelta
    path = tmp_path / "lines_L.csv"
    keys = []
    for i in range(14):
        day = (date(2026, 11, 7) + timedelta(days=i)).isoformat()
        keys.append((day, TAG))
    def write(label, extra=None):
        with path.open("w") as f:
            w = csv.writer(f)
            w.writerow(("date", "game", "player", "stat", "line", "over", "under", "m", "y"))
            for day, g in keys + ([extra] if extra else []):
                w.writerow((day, g, "123", "PTS", 15.5, 1.8, 2.0, .60, label))
        monkeypatch.setattr(inv, "L_LINES_SHA", inv.baseline.file_sha(path))
    write("must not parse")
    decisions = {k: (2.5, None) for k in keys}
    original = inv.power(decisions, tmp_path)
    assert original["spread"]["evaluation_days"] == 4
    assert original["spread"]["paired_line_keys"] == 14
    assert original["spread"]["power"] < .5 and not original["spread"]["opened"]
    assert original["both"]["evaluation_days"] == original["total"]["days"] == 0
    write("changed")
    assert inv.power(decisions, tmp_path) == original
    write("changed", keys[0])
    with pytest.raises(ValueError, match="duplicate"):
        inv.power(decisions, tmp_path)
    write("ignored", ("2026-12-01", TAG))
    with pytest.raises(ValueError, match="unexpected date"):
        inv.power(decisions, tmp_path)


def test_raw_research_spread_alone_opposite_lines_and_conflict_with_legacy():
    sides = [dict(name="Boston Celtics", line="+3", price=1.9),
             dict(name="Los Angeles Lakers", line="-3", price=1.9)]
    raw = dict(game_spreads=[dict(market="Line", selections=sides)], captured_at=AT.isoformat())
    q = dict(quote(), research_markets=raw, game_lines={})
    assert inv.lines(q, DAY, TAG, AT)[0] == 3.
    assert inv.lines(dict(q, game_lines={"spread_away": "-3"}), DAY, TAG, AT)[0] is None
    sides[1]["line"] = "-4"
    assert inv.lines(q, DAY, TAG, AT)[0] is None


def test_manifest_bound_copies_missing_first_spread_no_morning_substitution(tmp_path):
    import hashlib
    import json

    root, mirror, ledger = (tmp_path / n for n in ("analysis", "mirror", "ledger"))
    ledger.mkdir()
    odds_name = f"Sportsbet_Odds_{TAG}.json"
    sid, later = "20261114-210500-000000", "20261114-214500-000000"
    second = inv._aware("2026-11-14T21:45:00+11:00")
    def save(base, which, clock, book):
        folder = base / (DAY + " NBA Analysis")
        snap = inv.prediction_snapshot_dir(folder) / which
        snap.mkdir(parents=True)
        raw = json.dumps(book).encode()
        (snap / odds_name).write_bytes(raw)
        m = dict(target_date=DAY, snapshot_role="production", game_tags=[TAG], created_at=clock.isoformat(),
                 files=[dict(name=odds_name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())])
        (snap / "manifest.json").write_text(json.dumps(m))
        return snap
    before = dict(quote(), game_lines={})
    rows = []
    for sid_i, at, book in [(sid, AT, before), (later, second, quote())]:
        for base in (root, mirror):
            save(base, sid_i, at, book)
        rows.append(dict(target_date=DAY, row_type="model_obs", game_tag=TAG, snapshot_role="production",
                         tip_off=TIP, tip_source="official_schedule", recorded_at=at.isoformat(),
                         odds_captured_at=inv._aware(CAP, naive_tz=inv.SYDNEY).isoformat(),
                         tip_unknown=False, post_tip=False, late_write=False,
                         snapshot_created_at=at.isoformat(), snapshot_id=sid_i))
    (ledger / f"{DAY}.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    result, counts = inv.sportsbet([root, mirror], ledger)
    assert result == {(DAY, TAG): (None, None)} and counts["snapshot_spread"] == 1
    assert inv.sportsbet([mirror, root], ledger) == (result, counts)
    folder = inv.prediction_snapshot_dir(root / (DAY + " NBA Analysis")) / sid
    (folder / odds_name).write_text(json.dumps(quote()))
    with pytest.raises(ValueError, match="integrity"):
        inv.sportsbet([root, mirror], ledger)


def test_conflicting_event_identity_across_retried_sources(tmp_path):
    import json
    roots = [tmp_path / "one", tmp_path / "two"]
    for event, base in enumerate(roots, 1):
        folder = base / (DAY + " NBA Analysis")
        folder.mkdir(parents=True)
        (folder / f"Sportsbet_Odds_{TAG}.json").write_text(json.dumps(dict(quote(), sportsbet_event_id=event)))
    with pytest.raises(ValueError, match="event identity"):
        inv.sportsbet(roots, tmp_path)


def test_espn_cached_open_pair_is_not_a_pretip_receipt(tmp_path, monkeypatch):
    import json
    import nba_espn_http as http
    import nba_espn_lineups as lineups
    import wongchoi_paths
    monkeypatch.setenv("WC_NBA_ESPN_BOX_DIR", str(tmp_path))
    monkeypatch.setenv("WC_NBA_ESPN_HTTP_DIR", str(tmp_path))
    monkeypatch.setattr(wongchoi_paths, "cold_file", lambda p, tier: p)
    board = tmp_path / "scoreboard"
    board.mkdir()
    (board / "2026-11-14.json").write_text('[{"id":"123","season_type":2}]')
    for forbidden in ("2026-10-28", "2026-11-02", "2026-11-30"):
        (board / (forbidden + ".json")).write_text("must not open")
    url = f"{lineups.SITE}/summary?event=123"
    path = http._cache_path(url)
    path.parent.mkdir(exist_ok=True)
    provider = dict(pointSpread={s: {"open": {"line": v}} for s, v in [("home", 3), ("away", -3)]},
                    total={s: {"open": {"line": v}} for s, v in [("over", "o222"), ("under", "u222")]})
    path.write_text(json.dumps(dict(url=url, fetched_at=TIP, payload=dict(
        header={"id": "123", "competitions": [{"date": TIP}]}, pickcenter=[provider]))))
    info = inv.espn_inventory()
    assert info["indexed"] == info["open_both"] == 1 and info["fetched_before_tip"] == 0


def test_hoopr_counts_games_once_and_rejects_flag_only_and_blocked_dates(tmp_path):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq
    for kind in ("schedule", "player", "team", "pbp"):
        (tmp_path / kind).mkdir()
    for kind in ("schedule", "player", "team"):
        pq.write_table(pa.table({"game_id": [1]}), tmp_path / kind / "one.parquet")
    days = [date(2026, 11, 14)] * 4 + [date(2026, 10, 28), date(2026, 11, 30), date(2026, 2, 8)]
    rows = pa.table(dict(game_date=days, season_type=[2]*7, game_id=[1, 1, 2, 3, 4, 5, 6],
                         game_spread=[0., 0., None, 7., 9., 10., 6.],
                         game_spread_available=[True, True, True, False, True, True, True]))
    pq.write_table(rows, tmp_path / "pbp" / "one.parquet")
    info = inv.hoopr_inventory(tmp_path)
    assert (info["regular_games"], info["spread_flag_and_value"]) == (3, 1)


def test_provider_level_offer_clock_is_flagged_for_review():
    assert inv.clock_fields({"pointSpread": {"home": {"open": {"lastUpdated": "timestamp"}}},
                             "lastModified": "timestamp"}) == {
        "lastModified", "pointSpread.home.open.lastUpdated"}


def test_daily_espn_only_catalogues_development_filenames(tmp_path):
    for day in (DAY, "2026-10-29", "2026-12-01"):
        folder = tmp_path / day
        folder.mkdir()
        for n in ("depthchart_BOS.json", "injuries.json", "manifest.json"):
            (folder / n).write_text("contents must never be needed")
    assert inv.daily_espn(tmp_path) == {"days": 1, "depthchart": 1, "injuries.json": 1, "manifest.json": 1}
