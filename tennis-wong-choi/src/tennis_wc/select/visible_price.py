"""Display-only Sportsbet quote from the latest recorded event capture."""
from datetime import datetime


def visible_price(conn, pick):
    unknown = {"status": "unknown", "odds": None, "captured_at": None}
    market, selection = pick.get("feed_market_name"), pick.get("feed_selection_name")
    if not market or not selection:
        return unknown
    try:
        cap = conn.execute("""SELECT raw_response_id, captured_at, source_provider, bookmaker, listed
            FROM market_captures WHERE match_id=? AND source_provider IN ('sportsbet','sportsbet_scrape')
            AND target_table='market_odds_snapshots' ORDER BY id DESC LIMIT 1""", (pick["match_id"],)).fetchone()
        if not cap:
            return unknown
        cap = dict(cap)
        captured = datetime.fromisoformat(cap['captured_at'].replace('Z', '+00:00'))
        frozen = datetime.fromisoformat(pick['featured_at'].replace('Z', '+00:00'))
        if captured.tzinfo is None or frozen.tzinfo is None or captured < frozen:
            return unknown
        rows = conn.execute("""SELECT odds FROM market_odds_snapshots WHERE match_id=? AND raw_response_id=?
            AND source_provider=? AND lower(trim(bookmaker))=lower(trim(?))
            AND market_name=? AND selection_name=?""", (pick['match_id'], cap['raw_response_id'],
            cap['source_provider'], cap['bookmaker'], market, selection)).fetchall()
        if len(rows) > 1:
            return unknown
        if not rows and cap["listed"]:
            receipt = conn.execute("SELECT endpoint FROM raw_api_responses WHERE id=?",
                                   (cap["raw_response_id"],)).fetchone()
            if not receipt or receipt[0] != "/event-odds":
                return unknown
        return {"status": "visible" if rows else "withdrawn", "odds": float(rows[0][0]) if rows else None,
                "captured_at": cap['captured_at']}
    except (KeyError, TypeError, ValueError, AttributeError):
        return unknown
    except Exception as exc:
        import sqlite3
        if isinstance(exc, sqlite3.Error):
            return unknown
        raise
