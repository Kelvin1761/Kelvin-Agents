"""Betfair 接力只入 Elo：關住零影響，唔寫往績，更正會跟，唔重複計。"""
from __future__ import annotations

from test_tennisexplorer_history import _setup

from tennis_wc.model import elo_betfair as bf
from tennis_wc.model import match
from tennis_wc.model.elo_builder import build_sackmann_elo
from tennis_wc.model.elo_history import start_of_day_rating

NOW = "2026-12-20T00:00:00Z"


def _world(tmp_path, monkeypatch):
    conn = _setup(tmp_path, monkeypatch)
    from tennis_wc.sources.identity import ensure_identity_schema

    conn.execute("PRAGMA foreign_keys=OFF")
    ensure_identity_schema(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS betfair_markets (market_id TEXT PRIMARY KEY, event_name TEXT, competition TEXT, market_start_utc TEXT, "
                 "runner_a TEXT, runner_b TEXT, selection_a INTEGER, selection_b INTEGER, first_seen_at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS betfair_results (market_id TEXT PRIMARY KEY, outcome TEXT, winner_selection INTEGER, observed_at TEXT)")
    for pid, name in ((1, "Rira Kosaka"), (2, "Sofia Avataneo"), (3, "Kosaka R.")):
        conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','t',?,?)", (pid, name, NOW, NOW))
    return conn


def _market(conn, mid="1.1", a="Rira Kosaka", b="Sofia Avataneo", winner=11, outcome="WINNER", start="2026-12-18T15:00:00Z"):
    conn.execute("INSERT INTO betfair_markets VALUES (?,?,'ITF W35 Nagoya',?,?,?,11,12,?)", (mid, f"{a} v {b}", start, a, b, NOW))
    conn.execute("INSERT INTO betfair_results VALUES (?,?,?,?)", (mid, outcome, winner, NOW))
    conn.commit()


def _known(day, winner=1, loser=2, provider="tennisexplorer"):
    return {"source_provider": provider, "match_date": day, "player_id": winner, "opponent_id": loser}


def test_full_names_only_and_sydney_date(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    _market(conn, "1.2", "R Kosaka", "Sofia Avataneo", start="2026-12-19T15:00:00Z")
    _market(conn, "1.3", winner=None, outcome="NO_WINNER", start="2026-12-20T15:00:00Z")
    rows, counts = bf.winner_rows(conn, [])
    assert [(r["player_id"], r["opponent_id"], r["match_date"]) for r in rows] == [(1, 2, "2026-12-19")]
    assert counts == {"markets": 2, "used": 1, "known": 0, "identity_unclear": 1}
    conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (9,'Sofia Avataneo','WTA','t',?,?)", (NOW, NOW))
    assert bf.winner_rows(conn, [])[0] == []                    # 兩個同名：唔估
    conn.execute("UPDATE players SET canonical_player_id=2 WHERE id=9")
    assert len(bf.winner_rows(conn, [])[0]) == 1                # 已證實同一人


def test_known_matches_are_not_counted_twice_but_rematches_are(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    used = lambda *known: bf.winner_rows(conn, list(known))[1]["used"]  # noqa: E731
    assert used(_known("2026-12-18")) == 0
    assert used(_known("2026-12-11")) == 1                                                     # 上星期對過，另一場
    assert used(_known("2026-12-14", provider="tennismylife_history")) == 0                    # 年度檔記開始日
    assert used(_known("2026-12-14", 2, 1, provider="tennismylife_history")) == 1              # 贏家唔同，係另一場


def test_builder_is_untouched_when_off_and_follows_corrections_when_on(tmp_path, monkeypatch):
    conn = _world(tmp_path, monkeypatch)
    _market(conn)
    assert bf.ENABLED is False
    assert "betfair" not in build_sackmann_elo() and start_of_day_rating(conn, 1, "2026-12-25") is None
    monkeypatch.setattr(bf, "ENABLED", True)
    monkeypatch.setattr(match, "ELO_VERSION", "v1")
    assert "betfair" not in build_sackmann_elo()                # 只配新版
    monkeypatch.setattr(match, "ELO_VERSION", "v2")
    assert build_sackmann_elo()["betfair"]["used"] == 1
    assert start_of_day_rating(conn, 1, "2026-12-25") > 1500 > start_of_day_rating(conn, 2, "2026-12-25")
    assert start_of_day_rating(conn, 1, "2026-12-19") is None   # 當日唔食自己賽果
    assert conn.execute("SELECT COUNT(*) FROM player_match_history").fetchone()[0] == 0
    conn.execute("UPDATE betfair_results SET winner_selection=12")
    conn.commit()
    build_sackmann_elo()
    assert start_of_day_rating(conn, 1, "2026-12-25") < 1500
    monkeypatch.setattr(bf, "ENABLED", False)
    build_sackmann_elo()
    assert start_of_day_rating(conn, 1, "2026-12-25") is None   # 關掉即還原
