"""Results-backed NBA and Tennis settlement proposals.

This module never writes a ledger.  It emits idempotent proposals only when
every required result can be tied to an official pipeline artifact.  The
Cloudflare settlement endpoint remains responsible for applying proposals to
the user's actual odds and stake while preserving an audit trail.
"""
from __future__ import annotations

import json
import re
import unicodedata
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from .multisport_exporter import export_nba_snapshot, nba_no_firewall

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".agents" / "skills" / "nba"))
from nba_game_void import combo_outcome, game_void_reason
from nba_results_brief import EVIDENCE_ARCHIVE_FROM, current_brief_bytes, results_brief_bytes_by_sha
from nba_daily_auto import nba_market_ledger
from nba_reflector.scripts.verify_props_hits import participation, get_leg_player_actual


SETTLED_MAP = {
    "WON": "won",
    "WIN": "won",
    "LOST": "lost",
    "LOSS": "lost",
    "VOID": "void",
    "PUSH": "void",
}
SYDNEY = ZoneInfo("Australia/Sydney")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return bool(
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,),
        ).fetchone()
    )


def _settled_status(value: Any) -> Optional[str]:
    return SETTLED_MAP.get(str(value or "").strip().upper())


def _derive_combo_status(legs: Iterable[Dict[str, Any]]) -> str:
    statuses = [str(leg.get("status") or "pending") for leg in legs]
    if "lost" in statuses:
        return "lost"
    if "pending" in statuses:
        return "pending"
    if statuses and all(status == "void" for status in statuses):
        return "void"
    return "won" if statuses else "pending"


def _latest_match_result(connection: sqlite3.Connection, match_id: int) -> Optional[sqlite3.Row]:
    return connection.execute(
        """
        SELECT r.winner_player_id, r.source_provider, r.score_json,
               m.player_a_id, m.player_b_id
        FROM matches m
        LEFT JOIN match_results r ON r.id = (
            SELECT r2.id FROM match_results r2
            WHERE r2.match_id = m.id
            ORDER BY r2.id DESC LIMIT 1
        )
        WHERE m.id = ?
        """,
        (match_id,),
    ).fetchone()


def _settle_tennis_leg(connection: sqlite3.Connection, leg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    match_id = leg.get("match_id")
    if match_id is None:
        return None
    result = _latest_match_result(connection, int(match_id))
    if not result or result["winner_player_id"] is None:
        return None
    market_key = str(leg.get("market_key") or "")
    if market_key != "match_winner":
        # The native tennis settlement engine handles the broader prop surface.
        # Dashboard auto-settlement remains strict until the tracker preserves a
        # per-leg result payload for those markets.
        return None
    winner_side = (
        "player_a"
        if int(result["winner_player_id"]) == int(result["player_a_id"])
        else "player_b"
    )
    status = "won" if str(leg.get("selection_side") or "") == winner_side else "lost"
    return {
        "selection": str(leg.get("selection_name") or ""),
        "market": str(leg.get("market_name") or market_key),
        "line": leg.get("line"),
        "odds": leg.get("odds"),
        "status": status,
        "settlement_source": "tennis_wc.db",
        "settlement_ref": f"match_results:{match_id}:{result['source_provider']}",
    }


PROP_SETTLEMENT_WINDOW_DAYS = 7  # match_date in [today - 6, today]: seven calendar days


def settlement_window(today: date) -> tuple[str, str]:
    start = today - timedelta(days=PROP_SETTLEMENT_WINDOW_DAYS - 1)
    return start.isoformat(), today.isoformat()


def _drop_conflicting_proposals(
    settlements: List[Dict[str, Any]], warnings: List[str]
) -> List[Dict[str, Any]]:
    """Same source_id twice with different results: submit neither, warn.
    Identical duplicates collapse to the first one."""
    statuses: Dict[str, set] = {}
    for row in settlements:
        statuses.setdefault(row["source_id"], set()).add(row["status"])
    kept: List[Dict[str, Any]] = []
    seen: set = set()
    for row in settlements:
        source_id = row["source_id"]
        if len(statuses[source_id]) > 1:
            warning = f"tennis_batch_conflict:{source_id}:{'/'.join(sorted(statuses[source_id]))}"
            if warning not in warnings:
                warnings.append(warning)
            continue
        if source_id in seen:
            continue
        seen.add(source_id)
        kept.append(row)
    return kept


def _disputed_match_ids(connection: sqlite3.Connection, match_ids: Iterable[Any]) -> set:
    """Same rule as the tracking page: DISPUTED or mock fixtures are unverified."""
    ids = sorted({int(i) for i in match_ids if i is not None})
    if not ids or not _table_exists(connection, "matches"):
        return set()
    columns = {row[1] for row in connection.execute("PRAGMA table_info(matches)")}
    rules = [(col, value) for col, value in (("fixture_status", "DISPUTED"), ("source_provider", "mock"))
             if col in columns]
    if not rules:
        return set()
    checks = [f"{col} = ?" for col, _ in rules]
    values = [value for _, value in rules]
    rows = connection.execute(
        f"SELECT id FROM matches WHERE id IN ({','.join('?' * len(ids))}) AND ({' OR '.join(checks)})",
        [*ids, *values],
    ).fetchall()
    return {int(row[0]) for row in rows}


def _prop_tracker_settlements(
    connection: sqlite3.Connection, today: date
) -> tuple[List[Dict[str, Any]], List[str]]:
    """Proposals for dashboard ids ``tennis:prop:<id>`` / ``tennis:featured:<prop_id>``.

    Results come only from prop_tracker (the single settlement source since the
    2026-11-06 rebuild), matched by exact row id.  Pending, unknown, disputed,
    missing or conflicting rows are never proposed; they leave a warning instead.

    Always the rolling seven-day window, never ``--date``: the 18:00 run only
    passes yesterday, and a result written after that run (e.g. featured:663373,
    result landed 23:29 the next day) must still be picked up on later runs.
    ``is_value`` is deliberately not filtered: pre-start repricing can drop it to
    0 after the user already recorded the bet, and the official result still
    applies to that exact prop id.
    """
    start, end = settlement_window(today)
    params: tuple[Any, ...] = (start, end)
    props = [dict(r) for r in connection.execute(
        """
        SELECT id, match_id, match_date, result_status, updated_at, settled_at
        FROM prop_tracker
        WHERE match_date >= ? AND match_date <= ?
        ORDER BY id
        """,
        params,
    ).fetchall()]
    featured: List[Dict[str, Any]] = []
    if _table_exists(connection, "featured_picks"):
        featured = [dict(r) for r in connection.execute(
            """
            SELECT id, prop_id, match_id, match_date
            FROM featured_picks
            WHERE match_date >= ? AND match_date <= ?
            ORDER BY id
            """,
            params,
        ).fetchall()]
    # A featured pick's prop may sit outside the window (rescheduled match).
    prop_by_id = {row["id"]: row for row in props}
    missing_ids = sorted({f["prop_id"] for f in featured if f["prop_id"] not in prop_by_id and f["prop_id"] is not None})
    if missing_ids:
        for r in connection.execute(
            f"SELECT id, match_id, match_date, result_status, updated_at, settled_at FROM prop_tracker "
            f"WHERE id IN ({','.join('?' * len(missing_ids))})",
            missing_ids,
        ).fetchall():
            prop_by_id[r["id"]] = dict(r)
    disputed = _disputed_match_ids(connection, [r["match_id"] for r in prop_by_id.values()])
    featured_count: Dict[Any, int] = {}
    for f in featured:
        featured_count[f["prop_id"]] = featured_count.get(f["prop_id"], 0) + 1

    settlements: List[Dict[str, Any]] = []
    warnings: List[str] = []

    def propose(source_id: str, prop: Dict[str, Any], label: str) -> None:
        raw = str(prop.get("result_status") or "PENDING").strip().upper()
        if prop.get("match_id") is not None and int(prop["match_id"]) in disputed:
            warnings.append(f"tennis_result_disputed:{source_id}")
            return
        if raw == "PENDING":
            warnings.append(f"tennis_result_pending:{source_id}")
            return
        status = _settled_status(raw)
        if not status:
            warnings.append(f"tennis_result_unknown_status:{source_id}:{raw}")
            return
        stamp = prop.get("settled_at") or prop.get("updated_at")
        settlements.append(
            {
                "source_id": source_id,
                "sport": "tennis",
                "status": status,
                "source": "tennis_wc.db",
                "source_ref": f"prop_tracker#{prop['id']}",
                "reason": f"Tennis prop_tracker official settlement ({label}, {raw})",
                "settled_at": stamp,
                "idempotency_key": f"{source_id}:{stamp}:{status}",
            }
        )

    for prop in props:
        propose(f"tennis:prop:{prop['id']}", prop, "prop")
    for f in featured:
        source_id = f"tennis:featured:{f['prop_id']}"
        if featured_count.get(f["prop_id"], 0) > 1:
            warnings.append(f"tennis_featured_conflict:{source_id}:duplicate_pick")
            continue
        prop = prop_by_id.get(f["prop_id"])
        if prop is None:
            warnings.append(f"tennis_featured_unmatched:{source_id}")
            continue
        if prop.get("match_id") != f.get("match_id"):
            warnings.append(f"tennis_featured_conflict:{source_id}:match_id")
            continue
        propose(source_id, prop, "featured")
    return settlements, list(dict.fromkeys(warnings))


def export_tennis_settlements(
    db_path: Path, target_date: Optional[str] = None, today: Optional[date] = None
) -> Dict[str, Any]:
    db_path = Path(db_path)
    if not db_path.is_file():
        return {
            "sport": "tennis",
            "generated_at": _utc_now(),
            "validation_status": "unavailable",
            "settlements": [],
            "warnings": ["tennis_database_not_found"],
        }
    connection = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    today = today or datetime.now(SYDNEY).date()
    settlements: List[Dict[str, Any]] = []
    warnings: List[str] = []
    prop_available = _table_exists(connection, "prop_tracker")
    if prop_available:
        settlements, warnings = _prop_tracker_settlements(connection, today)
    else:
        warnings.append("missing_tennis_table:prop_tracker")
    # Legacy ledgers (clv_tracker has had no new rows since 2026-11-05).
    required = ["matches", "match_results", "clv_tracker", "combo_tracker"]
    missing = [name for name in required if not _table_exists(connection, name)]
    if missing:
        connection.close()
        if prop_available:
            settlements = _drop_conflicting_proposals(settlements, warnings)
            return {
                "sport": "tennis",
                "generated_at": _utc_now(),
                "validation_status": "valid" if settlements else "unavailable",
                "settlements": settlements,
                "warnings": warnings,
            }
        return {
            "sport": "tennis",
            "generated_at": _utc_now(),
            "validation_status": "blocked",
            "settlements": [],
            "warnings": warnings + [f"missing_tennis_table:{name}" for name in missing],
        }

    # --date narrows the legacy sources to that one day; otherwise they share the
    # seven-day window so a full-history run can never resubmit old ledgers.
    if target_date:
        date_clause = " AND match_date = ?"
        params: tuple[Any, ...] = (target_date,)
    else:
        date_clause = " AND match_date >= ? AND match_date <= ?"
        params = settlement_window(today)
    singles = connection.execute(
        f"""
        SELECT id, source_id, match_id, match_date, result_status,
               profit_loss_units, updated_at
        FROM clv_tracker
        WHERE recommendation_type = 'MARKET_LEG'
          AND result_status IN ('WON', 'LOST', 'VOID', 'PUSH')
          {date_clause}
        ORDER BY updated_at, id
        """,
        params,
    ).fetchall()
    combos = connection.execute(
        f"""
        SELECT id, combo_key, match_date, legs_json, combo_odds,
               result_status, profit_loss_units, settled_at, updated_at
        FROM combo_tracker
        WHERE result_status IN ('WON', 'LOST', 'VOID', 'PUSH')
          {date_clause}
        ORDER BY updated_at, id
        """,
        params,
    ).fetchall()

    for row in singles:
        status = _settled_status(row["result_status"])
        if not status:
            continue
        settlements.append(
            {
                "source_id": f"tennis:market:{row['source_id']}",
                "sport": "tennis",
                "status": status,
                "source": "tennis_wc.db",
                "source_ref": f"clv_tracker#{row['id']}",
                "reason": "Tennis native CLV tracker settlement",
                "settled_at": row["updated_at"],
                "idempotency_key": f"tennis:clv:{row['id']}:{row['updated_at']}:{status}",
            }
        )

    for row in combos:
        try:
            raw_legs = json.loads(row["legs_json"] or "[]")
        except (TypeError, ValueError):
            raw_legs = []
        resolved_legs = [
            _settle_tennis_leg(connection, leg)
            for leg in raw_legs
            if isinstance(leg, dict)
        ]
        if not raw_legs or any(leg is None for leg in resolved_legs):
            warnings.append(f"tennis_combo_leg_unresolved:{row['combo_key']}")
            continue
        legs = [leg for leg in resolved_legs if leg is not None]
        status = _derive_combo_status(legs)
        tracker_status = _settled_status(row["result_status"])
        if tracker_status and tracker_status != status:
            warnings.append(f"tennis_combo_tracker_disagreement:{row['combo_key']}")
        settlements.append(
            {
                "source_id": f"tennis:combo:{row['combo_key']}",
                "sport": "tennis",
                "status": status,
                "legs": legs,
                "source": "tennis_wc.db",
                "source_ref": f"combo_tracker#{row['id']}",
                "reason": "Independently resolved each combo leg from match_results",
                "settled_at": row["settled_at"] or row["updated_at"],
                "idempotency_key": (
                    f"tennis:combo:{row['id']}:{row['updated_at']}:{status}"
                ),
            }
        )
    connection.close()
    settlements = _drop_conflicting_proposals(settlements, warnings)
    return {
        "sport": "tennis",
        "generated_at": _utc_now(),
        "validation_status": "valid" if settlements else "unavailable",
        "settlements": settlements,
        "warnings": warnings,
    }


_LETTER_FOLDS = str.maketrans({"đ": "d", "ð": "d", "ł": "l", "ø": "o", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe"})


def _normalise_name(value: Any) -> str:
    """Accent-insensitive name key.

    The old ``[^a-z0-9]`` strip deleted accented letters outright, so ``Luka Dončić``
    became ``lukaonic`` and never matched ``Luka Doncic`` - every combo containing
    such a player was reported "leg unresolved" and silently left out of settlement
    (2026-10-22 GSW_LAL combos 1/2/3/X).  Decompose first, drop the combining marks,
    then keep letters and digits as before.
    """
    text = unicodedata.normalize("NFKD", str(value or "")).lower().translate(_LETTER_FOLDS)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]", "", text)


def _nba_stat(player: Dict[str, Any], stat: str) -> Optional[float]:
    direct = {
        "PTS": "pts",
        "REB": "reb",
        "AST": "ast",
        "3PM": "fg3m",
        "STL": "stl",
        "BLK": "blk",
        "TOV": "tov",
    }
    stat = str(stat or "").upper()
    if stat in direct:
        value = player.get(direct[stat])
    else:
        parts = {
            "PRA": ("pts", "reb", "ast"),
            "PR": ("pts", "reb"),
            "PA": ("pts", "ast"),
            "RA": ("reb", "ast"),
        }.get(stat)
        if not parts:
            return None
        values = [player.get(part) for part in parts]
        if any(value is None for value in values):
            return None
        value = sum(float(item) for item in values)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _find_nba_game(results: Dict[str, Any], event_name: str) -> Optional[Dict[str, Any]]:
    teams = [_canonical_nba_team(part) for part in str(event_name).split("@")]
    for game in results.get("games") or []:
        away = _canonical_nba_team((game.get("away") or {}).get("team"))
        home = _canonical_nba_team((game.get("home") or {}).get("team"))
        if len(teams) == 2 and teams == [away, home]:
            return game
    return None


def _canonical_nba_team(value: Any) -> str:
    aliases = {
        "GS": "GSW",
        "NO": "NOP",
        "NY": "NYK",
        "SA": "SAS",
        "UTAH": "UTA",
        "WSH": "WAS",
    }
    abbreviation = str(value or "").strip().upper()
    return aliases.get(abbreviation, abbreviation)


def _settle_nba_leg(game: Dict[str, Any], leg: Dict[str, Any], results_name: str) -> Optional[Dict[str, Any]]:
    player_name = str(leg.get("player") or "")
    stat = str(leg.get("stat") or "")
    line = leg.get("line")
    if not player_name or not stat or line is None:
        return None
    player = get_leg_player_actual(game.get("players") or [], leg)
    if not player:
        return None
    played, _void_reason = participation(player, game)
    if played == "unconfirmed":
        return None
    if played == "dnp":
        return {
            "selection": leg.get("selection") or "",
            "market": leg.get("market") or f"Player {stat}",
            "line": float(line),
            "odds": leg.get("odds"),
            "status": "void",
            "result_value": None,
            "settlement_source": "nba_reflector",
            "settlement_ref": results_name,
        }
    actual = _nba_stat(player, stat)
    if actual is None:
        return None
    return {
        "selection": leg.get("selection") or "",
        "market": leg.get("market") or f"Player {stat}",
        "line": float(line),
        "odds": leg.get("odds"),
        "status": "won" if actual >= float(line) else "lost",
        "result_value": actual,
        "settlement_source": "nba_reflector",
        "settlement_ref": results_name,
    }


def export_nba_settlements(analysis_dir: Path) -> Dict[str, Any]:
    analysis_dir = Path(analysis_dir)
    date_match = re.match(r"(\d{4}-\d{2}-\d{2}) NBA Analysis$", analysis_dir.name)
    if not analysis_dir.is_dir() or not date_match:
        return {
            "sport": "nba",
            "generated_at": _utc_now(),
            "validation_status": "unavailable",
            "settlements": [],
            "warnings": ["nba_analysis_directory_not_found"],
        }
    result_paths = [*analysis_dir.glob("Results_Brief_*.json"),
                    *(p.with_suffix(".json") for p in analysis_dir.glob("Results_Brief_*.index-partial"))]
    current_path = max(result_paths, default=None)
    current_error = None
    try:
        raw = current_brief_bytes(current_path) if current_path else None
        current_results = json.loads(raw) if raw is not None else {"index_partial": True}
    except OSError as exc:
        current_error = exc
        current_results = {}
    except ValueError:
        current_results = {}
    snapshot = export_nba_snapshot(
        analysis_dir.parent, target_date=date_match.group(1), firewall=nba_no_firewall,
        include_legacy_strategies=True,
    )
    rows = nba_market_ledger.read_rows(nba_market_ledger.read_root(), date_match.group(1))
    def canonical_tag(value):
        return "_".join(_canonical_nba_team(team) for team in str(value).split("_"))

    ledger = {}
    for row in rows:
        if row.get("row_type") != "settlement":
            continue
        key = (canonical_tag(row.get("game_tag") or ""), _normalise_name(row.get("player") or ""),
               str(row.get("market") or "").lower(), row.get("line"), row.get("side") or "over")
        ledger.setdefault(key, row)
    settlements: List[Dict[str, Any]] = []
    warnings: List[str] = []
    source_files = {current_path.name} if current_path else set()
    for recommendation in snapshot.get("recommendations") or []:
        event = recommendation.get("event_name") or ""
        tag = canonical_tag("_".join(part.strip() for part in event.split("@")))
        if recommendation.get("bet_type") == "combo":
            requested = recommendation.get("legs") or []
        else:
            requested = [{**(recommendation.get("settlement_contract") or {}),
                          "selection": recommendation.get("selection"),
                          "market": recommendation.get("market"), "odds": recommendation.get("odds")}]
        resolved = []
        reason = None
        refs = []
        unverified = False
        for leg in requested:
            stat = str(leg.get("stat") or "").lower()
            stat = {"3pm": "fg3m"}.get(stat, stat)
            key = (tag, _normalise_name(leg.get("player") or ""), stat, leg.get("line"), "over")
            row = ledger.get(key)
            sha = row.get("results_sha256") if row else None
            try:
                match = results_brief_bytes_by_sha(analysis_dir, sha) if sha else None
            except OSError:
                warnings.append(f"evidence_missing:{recommendation.get('id')}:{sha}")
                break
            settled = nba_market_ledger._aware(row.get("settled_at")) if row else None
            historical = bool(settled and settled.astimezone(nba_market_ledger.SYDNEY).date().isoformat() < EVIDENCE_ARCHIVE_FROM)
            if row and not match and not historical:
                warnings.append(f"evidence_missing:{recommendation.get('id')}:{sha}")
                break
            if row and not match:
                unverified = True
            if match:
                path, raw = match
                try:
                    results = json.loads(raw)
                    if not isinstance(results, dict) or results.get("index_partial"):
                        raise ValueError("invalid or partial results")
                except (OSError, ValueError):
                    warnings.append(f"evidence_missing:{recommendation.get('id')}:{sha}")
                    break
            else:
                if current_error:
                    warnings.append(f"evidence_missing:{recommendation.get('id')}:{sha}")
                    break
                if not current_path or current_results.get("index_partial"):
                    warnings.append("nba_results_index_partial" if current_path else "nba_results_brief_not_found")
                    break
                path, results = current_path, current_results
            game = _find_nba_game(results, event)
            if not game:
                warnings.append(f"nba_result_game_unmatched:{recommendation.get('id')}")
                break
            game_void = game_void_reason(game)
            if not game_void and not re.fullmatch(r"final(?:/\d*ot|\s+\([^()]+\))?", str(game.get("status") or "").strip(), re.I):
                warnings.append(f"nba_result_unconfirmed:{recommendation.get('id')}")
                break
            ref = str(path.relative_to(analysis_dir))
            source_files.add(ref)
            refs.append(ref)
            if game_void:
                reason = game_void
                resolved.append({"status": "void", "settlement_ref": ref})
            else:
                outcome = _settle_nba_leg(game, leg, ref)
                if outcome is None:
                    warnings.append(f"nba_{'combo_leg' if recommendation.get('bet_type') == 'combo' else 'single'}_unresolved:{recommendation.get('id')}")
                    break
                resolved.append(outcome)
        if not requested or len(resolved) != len(requested):
            continue
        if recommendation.get("bet_type") == "combo":
            outcomes = {"won": "hit", "lost": "miss", "void": "void", "pending": "unresolved"}
            state = combo_outcome([outcomes.get(leg.get("status"), "unresolved") for leg in resolved])
            status = {"win": "won", "loss": "lost", "void": "void", "pending": "pending"}[state]
            legs = [] if reason else resolved
        else:
            legs = []
            status = resolved[0]["status"]
        settlement = {
            "source_id": recommendation["id"], "sport": "nba", "status": status,
            "legs": legs, "source": "nba_reflector", "source_ref": refs[0],
            "reason": reason or "NBA Results Brief box-score settlement", "settled_at": _utc_now(),
            "idempotency_key": f"nba:{date_match.group(1)}:{recommendation['id']}:{status}",
        }
        if unverified:
            settlement["evidence_unverified"] = True
        settlements.append(settlement)
    return {
        "sport": "nba",
        "generated_at": _utc_now(),
        "validation_status": "valid" if settlements else "unavailable",
        "settlements": settlements,
        "warnings": warnings,
        "source_files": sorted(source_files),
    }
