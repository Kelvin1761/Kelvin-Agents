"""Betfair 贏家接力往績：唯一身份先收、唔重複、其他來源補返就退役、唔結算。"""
from __future__ import annotations

from test_tennisexplorer_history import _setup

from tennis_wc.sources import betfair_history as bh

NOW = "2026-12-20T00:00:00Z"


def _world(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("CREATE TABLE IF NOT EXISTS betfair_markets (market_id TEXT PRIMARY KEY, event_name TEXT, competition TEXT, market_start_utc TEXT, "
                 "runner_a TEXT, runner_b TEXT, selection_a INTEGER, selection_b INTEGER, first_seen_at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS betfair_results (market_id TEXT PRIMARY KEY, outcome TEXT, winner_selection INTEGER, observed_at TEXT)")
    for pid, name in ((1, "Rira Kosaka"), (2, "Sofia Avataneo"), (3, "Kosaka R.")):
        conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','t',?,?)", (pid, name, NOW, NOW))
    return conn


def _market(conn, mid="1.1", a="Rira Kosaka", b="Sofia Avataneo", winner=11, outcome="WINNER"):
    conn.execute("INSERT INTO betfair_markets VALUES (?,?,?,?,?,?,11,12,?)", (mid, f"{a} v {b}", "ITF W35 Nagoya", "2026-12-18T03:00:00Z", a, b, NOW))
    conn.execute("INSERT INTO betfair_results VALUES (?,?,?,?)", (mid, outcome, winner, NOW))


def _active(conn):
    return [tuple(r) for r in conn.execute("SELECT player_id, opponent_id, won FROM player_match_history "
                                          "WHERE history_status='ACTIVE' ORDER BY source_provider, won DESC")]


def test_winner_is_stored_once_on_the_full_name_player(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    assert bh.ingest(conn)["added"] == 1
    assert _active(conn) == [(1, 2, 1), (2, 1, 0)]
    again = bh.ingest(conn)
    assert (again["added"], again["unchanged"]) == (0, 1) and len(_active(conn)) == 2


def test_unclear_people_and_unfinished_markets_are_left_out(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (9,'Sofia Avataneo','WTA','t',?,?)", (NOW, NOW))
    _market(conn)                                                   # 兩個 Sofia Avataneo
    _market(conn, "1.2", "R Kosaka", "Rira Kosaka")                 # 縮寫
    _market(conn, "1.3", winner=None, outcome="NO_WINNER")
    assert bh.ingest(conn)["identity_unclear"] == 2 and _active(conn) == []


def test_another_source_arriving_later_retires_the_relay_row(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    bh.ingest(conn)
    for ref, p, o, won in (("x-winner", 1, 2, 1), ("x-loser", 2, 1, 0)):
        conn.execute("INSERT INTO player_match_history (provider_match_id,player_id,opponent_id,tour,match_date,tournament_external_id,tournament_level,"
                     "round,format,won,source_provider,raw_response_id,created_at) VALUES (?,?,?,'WTA','2026-12-14','T','ITF','R','BO3',?,'tennismylife_history',1,?)",
                     (ref, p, o, won, NOW))
    out = bh.ingest(conn)
    assert (out["known_elsewhere"], out["retired"]) == (1, 2) and _active(conn) == [(1, 2, 1), (2, 1, 0)]


def test_a_rematch_the_week_before_is_another_match(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    for ref, p, o, won, src, day in (("a", 1, 2, 0, "tennismylife_history", "2026-12-07"), ("b", 1, 2, 1, "tennisexplorer", "2026-12-11")):
        conn.execute("INSERT INTO player_match_history (provider_match_id,player_id,opponent_id,tour,match_date,tournament_external_id,tournament_level,"
                     "round,format,won,source_provider,raw_response_id,created_at) VALUES (?,?,?,'WTA',?,'T','ITF','R','BO3',?,?,1,?)",
                     (ref, p, o, day, won, src, NOW))
    assert bh.ingest(conn)["added"] == 1


def test_off_by_default_and_never_used_to_settle():
    from pathlib import Path

    assert bh.ENABLED is False and bh.ingest_daily() == {"enabled": False}
    settle = (Path(bh.__file__).parents[1] / "settle/results.py").read_text(encoding="utf-8")
    assert f"h.source_provider != '{bh.PROVIDER_NAME}'" in settle
