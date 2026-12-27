"""Display-only Sportsbet quote from the latest recorded event capture."""
from datetime import datetime
import json

from tennis_wc.sources.providers.sportsbet_scrape_provider import _SKIP_GROUP
from tennis_wc.store.payload_archive import read_payload


def visible_price(conn, pick, *, as_of=None):
    unknown = {"status": "unknown", "odds": None, "captured_at": None}
    market, selection = pick.get("feed_market_name"), pick.get("feed_selection_name")
    if not market or not selection:
        return unknown
    try:
        captures = conn.execute("""SELECT raw_response_id, captured_at, source_provider, bookmaker, listed
            FROM market_captures WHERE match_id=? AND source_provider IN ('sportsbet','sportsbet_scrape')
            AND target_table='market_odds_snapshots' ORDER BY id DESC""", (pick["match_id"],)).fetchall()
        cap = next((row for row in captures if as_of is None or
                    datetime.fromisoformat(row['captured_at'].replace('Z', '+00:00')) <= as_of), None)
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
            cols = {r[1] for r in conn.execute("PRAGMA table_info(raw_api_responses)")}
            if "response_json" not in cols:
                return unknown
            receipt = conn.execute("SELECT endpoint, response_json FROM raw_api_responses WHERE id=?",
                                   (cap["raw_response_id"],)).fetchone()
            if not receipt or receipt[0] != "/event-odds":
                return unknown
            raw = read_payload(conn, "raw_response", cap["raw_response_id"], receipt[1])
            body = json.loads(raw) if raw else None
            if not isinstance(body, dict):
                return unknown
            coverage = body.get("market_coverage")
            if not isinstance(coverage, dict) or coverage.get("groups_failed"):
                return unknown
            if "groups_skipped" in coverage:
                skipped = coverage["groups_skipped"]
                if not isinstance(skipped, list) or any(
                    not _SKIP_GROUP.search(str(g).lower()) for g in skipped
                ):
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
