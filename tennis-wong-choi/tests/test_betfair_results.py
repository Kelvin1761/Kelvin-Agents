"""Betfair 已收市場贏家記錄：只儲，唔入評分或結算。"""
from datetime import datetime, timezone

from tennis_wc.sources import betfair_prices as bp
from tennis_wc.store.db import get_connection
from tennis_wc.store.migrations import init_db

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _db(tmp_path, monkeypatch, starts):
    from conftest import configure_test_db
    configure_test_db(tmp_path, monkeypatch)
    init_db()
    with get_connection() as conn:
        bp.ensure_schema(conn)
        conn.executemany("INSERT INTO betfair_markets VALUES (?,?,?,?,?,?,?,?,?)",
                         [(m, "x v y", "c", s, "x", "y", 1, 2, s) for m, s in starts.items()])


def _book(market, a, b, status="CLOSED"):
    return {"marketId": market, "status": status,
            "runners": [{"selectionId": 1, "status": a}, {"selectionId": 2, "status": b}]}


def test_only_settled_markets_are_stored_and_never_asked_again(tmp_path, monkeypatch):
    start = "2026-12-20T01:00:00Z"
    _db(tmp_path, monkeypatch, {"won": start, "void": start, "open": start, "odd": start, "silent": start,
                                "future": "2026-12-20T11:30:00Z", "old": "2026-10-01T00:00:00Z"})
    asked = []

    def rpc(method, params):
        assert method == "listMarketBook"
        ids = set(params["marketIds"])
        asked.append(ids)
        if "open" in ids:                                    # 官方行為：混埋問只答開緊嘅
            return [_book("open", "ACTIVE", "ACTIVE", "OPEN")]
        return [b for b in (_book("won", "LOSER", "WINNER"), _book("void", "REMOVED", "REMOVED"),
                            _book("odd", "WINNER", "WINNER")) if b["marketId"] in ids]
    with get_connection() as conn:
        out = bp.collect_results(conn, NOW, rpc)
        assert out == {"asked": 5, "winner": 1, "no_winner": 1, "open_or_missing": 3}
        assert {tuple(r)[:3] for r in conn.execute("SELECT * FROM betfair_results")} == {("won", "WINNER", 2), ("void", "NO_WINNER", None)}
        bp.collect_results(conn, NOW, rpc)
    assert asked[2] == {"open", "odd", "silent"} and asked[3] == {"odd", "silent"}


def test_silent_markets_cannot_starve_older_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "RESULT_LIMIT", 4)
    starts = {f"silent{i}": f"2026-12-19T0{i}:00:00Z" for i in range(6)}
    _db(tmp_path, monkeypatch, {**starts, "old": "2026-12-01T00:00:00Z"})
    with get_connection() as conn:
        for _ in range(60):
            bp.collect_results(conn, NOW, lambda _m, p: [_book("old", "WINNER", "LOSER")] if "old" in p["marketIds"] else [])
        assert conn.execute("SELECT market_id FROM betfair_results").fetchall()[0][0] == "old"


def test_result_failure_does_not_lose_the_price_capture(tmp_path, monkeypatch):
    from scripts import tennis_betfair_tick as tick
    _db(tmp_path, monkeypatch, {})

    def boom(_conn):
        raise RuntimeError("x")
    with get_connection() as conn:
        out = tick.run_tick(conn, snapshot=lambda _c: {"markets": 1}, results=boom)
    assert out == {"betfair": {"markets": 1}, "results_error": "RuntimeError: x"}
