from __future__ import annotations

import json
import re
import unicodedata
from contextlib import nullcontext
from datetime import datetime

from tennis_wc.store.db import get_connection
from tennis_wc.store.ranking_reads import has_newer_official_rank
from tennis_wc.model.history import active_clause
from tennis_wc.sources.raw_response_store import utc_now
from tennis_wc.sources.name_matching import normalise_player_name as identity_name


_PLACEHOLDER_PLAYER_NAMES = {
    "",
    "unknown",
    "unknown player",
    "tbd",
    "none",
    "null",
}
_MISSING_PROVIDER_IDS = {"", "none", "null", "tbd", "unknown"}


class PlayerIdentityConflict(ValueError):
    """A supplied identity disagrees with an existing mapping or merge target."""

    def __init__(self, message, *, old_name=None):
        super().__init__(message)
        self.old_name = old_name


def _identity_agrees(row, name: str, tour: str, *, allow_middle_omission: bool = False) -> bool:
    old_tokens = identity_name(row["name"]).split()
    new_tokens = identity_name(name).split()
    same_name = (set(old_tokens) == set(new_tokens) or (
        len(old_tokens) >= 2 and len(new_tokens) >= 2 and old_tokens[1:] == new_tokens[1:]
        and old_tokens[0][0] == new_tokens[0][0]
        and (len(old_tokens[0]) == 1 or len(new_tokens[0]) == 1)))
    if not same_name and allow_middle_omission:
        short, long = sorted((old_tokens, new_tokens), key=len)
        # Existing merge targets often omit middle names (Taylor Harry Fritz /
        # Taylor Fritz). Require the full first and last tokens to agree and
        # every shorter-name token in order. No surname-only/initial fuzzy match.
        remaining = iter(long)
        same_name = (len(short) >= 2 and short[0] == long[0] and short[-1] == long[-1]
                     and all(token in remaining for token in short))
    same_tour = str(row["tour"] or "UNKNOWN").upper() in {"UNKNOWN", tour} or tour == "UNKNOWN"
    return same_name and same_tour


def valid_player_identity(provider_player_id: str | None, name: str | None) -> bool:
    """Return whether a provider supplied enough identity to persist a player.

    A missing provider id used to be stringified to ``"None"`` and every such
    row was then mapped to the same ``Unknown Player`` entity.  That polluted
    matches, history and fixture coverage.  Identity ingestion now fails closed.
    """
    provider_key = str(provider_player_id or "").strip().lower()
    name_key = normalise_player_name(str(name or ""))
    return provider_key not in _MISSING_PROVIDER_IDS and name_key not in _PLACEHOLDER_PLAYER_NAMES


def _canonical_player_row(conn, name: str, tour: str, exclude_id: int | None = None):
    """Prefer the exact-name/tour entity with the richest usable history."""
    params: list[object] = [name, tour]
    excluded = ""
    if exclude_id is not None:
        excluded = "AND p.id != ?"
        params.append(exclude_id)
    return conn.execute(
        f"""
        SELECT p.id, p.name, p.tour,
               (SELECT COUNT(*) FROM player_match_history h WHERE h.player_id = p.id AND {active_clause("h")}) AS history_rows,
               (SELECT COUNT(*) FROM provider_entities pe
                WHERE pe.entity_type = 'player' AND pe.internal_entity_id = p.id) AS provider_links
        FROM players p
        WHERE lower(trim(p.name)) = lower(trim(?))
          AND p.tour = ?
          {excluded}
        ORDER BY history_rows DESC, provider_links DESC, p.id ASC
        LIMIT 1
        """,
        params,
    ).fetchone()


def _terminal_player_id(conn, player_id: int, name: str, tour: str) -> int:
    """Resolve through `players.canonical_player_id` before handing an id back.

    2026-08-27: fixtures dated 08-25 still pointed at ids merged away on 08-24,
    because this resolver reads `provider_entities` and same-name rows and never
    consulted the merge pointer -- a merged row keeps its name, so it keeps
    matching. 32 fixtures had landed that way, and the count grows every day the
    scheduler runs: merges decayed as fast as they were applied, which is why
    the merge machinery had "code and tests but no caller".
    """
    from tennis_wc.sources.identity import terminal_canonical_id

    terminal = int(terminal_canonical_id(conn, player_id) or player_id)
    row = conn.execute("SELECT * FROM players WHERE id = ?", (terminal,)).fetchone()
    # A compatible provider row is insufficient when its merge pointer lands
    # on a different person. Raising inside the caller's transaction rolls
    # back the tentative attributes/mapping as well as withholding the id.
    if (row is None or dict(row).get("canonical_player_id") is not None
            or not _identity_agrees(row, name, tour, allow_middle_omission=True)):
        actual = row["name"] if row else None
        raise PlayerIdentityConflict(
            f"canonical player identity changed: {player_id} -> {terminal}: {name!r} -> {actual!r}", old_name=actual
        )
    return terminal


def _proven_merged_source_target(conn, row, name: str, tour: str) -> int | None:
    """Accept a stale tour only with exact source names and a complete merge receipt."""
    if normalise_player_name(str(row["entity_name"] or "")) != normalise_player_name(name):
        return None
    if normalise_player_name(row["name"]) != normalise_player_name(name):
        return None
    return proven_merge_target(conn, int(row["internal_entity_id"]), name, tour)


def proven_merge_target(conn, original: int, name: str, tour: str) -> int | None:
    """Resolve an old player ID only with a matching name, merge receipts and surviving alias."""
    from tennis_wc.sources.name_matching import normalise_player_name as alias_name

    key = normalise_player_name(name)
    tokens = alias_name(name).split()
    if tour not in {"ATP", "WTA"} or len(tokens) < 2 or any(len(t) < 2 for t in tokens):
        return None
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('player_aliases','player_merge_log')"
    )}
    if tables != {"player_aliases", "player_merge_log"}:
        return None
    if "canonical_player_id" not in {r[1] for r in conn.execute("PRAGMA table_info(players)")}:
        return None
    current = original
    seen: set[int] = set()
    for _ in range(16):
        if current in seen:
            return None
        seen.add(current)
        player = conn.execute(
            "SELECT name,tour,canonical_player_id FROM players WHERE id=?", (current,)
        ).fetchone()
        if player is None or normalise_player_name(player["name"]) != key:
            return None
        parent = player["canonical_player_id"]
        if parent is None:
            alias = conn.execute(
                "SELECT canonical_player_id,source FROM player_aliases WHERE alias_norm=?",
                (alias_name(name),),
            ).fetchone()
            if (current != original and player["tour"] == tour and alias is not None
                    and alias["source"] == "merge"
                    and int(alias["canonical_player_id"]) in seen - {original}):
                return current
            return None
        log = conn.execute(
            "SELECT canonical_player_id,canonical_name,duplicate_name,merged_at "
            "FROM player_merge_log WHERE duplicate_id=? ORDER BY id DESC LIMIT 1", (current,)
        ).fetchone()
        if (log is None or log["canonical_player_id"] != parent or not log["merged_at"]
                or any(normalise_player_name(str(log[k] or "")) != key
                       for k in ("canonical_name", "duplicate_name"))):
            return None
        try:
            datetime.fromisoformat(str(log["merged_at"]).replace("Z", "+00:00"))
        except ValueError:
            return None
        current = int(parent)
    return None


def _provider_player(conn, provider_name, provider_player_id):
    return conn.execute(
        """SELECT pe.internal_entity_id, pe.entity_name, p.name, p.tour FROM provider_entities pe
        JOIN players p ON p.id = pe.internal_entity_id
        WHERE pe.provider_name=? AND pe.entity_type='player' AND pe.provider_entity_id=?""",
        (provider_name, provider_player_id),
    ).fetchone()


def _player_choice(conn, provider, key, name, tour):
    from tennis_wc.sources.identity import terminal_canonical_id

    alias = None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='player_aliases' AND type='table'").fetchone():
        alias = conn.execute("SELECT canonical_player_id FROM player_aliases WHERE alias_norm=? AND source='official_ranking'",
                             (identity_name(name),)).fetchone()
    if not alias:
        row, pid = _existing_player_choice(conn, provider, key, name, tour)
        return row, pid, name

    pid = terminal_canonical_id(conn, alias[0])
    player = conn.execute("SELECT name,tour FROM players WHERE id=?", (pid,)).fetchone()
    if not player or tour not in ("UNKNOWN", player["tour"]):
        raise PlayerIdentityConflict("official alias conflicts with player tour")
    row = _provider_player(conn, provider, key)
    if row:
        allowed = {identity_name(name), identity_name(player["name"])}
        if (terminal_canonical_id(conn, row["internal_entity_id"]) != pid or
                any(identity_name(row[k]) not in allowed for k in ("name", "entity_name"))):
            raise PlayerIdentityConflict("official alias conflicts with provider mapping")
        # Keep the original source binding. Terminal validation uses its certified new name.
        return row, row["internal_entity_id"], player["name"]
    return None, pid, player["name"]


def _anchored_name(conn, pid):
    official = conn.execute("""SELECT 1 FROM provider_entities WHERE entity_type='player' AND internal_entity_id=?
        AND (provider_entity_id LIKE 'atp_pdf:%' OR (provider_entity_id GLOB 'wta:[0-9]*'
             AND substr(provider_entity_id,5) NOT GLOB '*[^0-9]*')) LIMIT 1""", (pid,)).fetchone()
    if official:
        return True
    has_log = conn.execute("SELECT 1 FROM sqlite_master WHERE name='player_merge_log'").fetchone()
    return has_log and conn.execute("SELECT 1 FROM player_merge_log WHERE canonical_player_id=? LIMIT 1", (pid,)).fetchone()


def _existing_player_choice(conn, provider_name: str, provider_player_id: str, name: str, tour: str):
    """The existing selection policy, without changing a player or alias."""
    row = _provider_player(conn, provider_name, provider_player_id)
    if row is None:
        matched = _canonical_player_row(conn, name, tour)
        return None, int(matched["id"]) if matched else None
    if row["entity_name"] and not _identity_agrees(
            {"name": row["entity_name"], "tour": tour}, name, tour, allow_middle_omission=True):
        raise PlayerIdentityConflict(f"provider player identity changed: {provider_name}/{provider_player_id}: "
                                     f"{row['entity_name']!r} -> {name!r}", old_name=row["entity_name"])
    if not _identity_agrees(row, name, tour, allow_middle_omission=True):
        target = _proven_merged_source_target(conn, row, name, tour)
        if target is not None:
            return row, target
        raise PlayerIdentityConflict(f"provider player identity changed: {provider_name}/{provider_player_id}: "
                                     f"{row['name']!r} -> {name!r}", old_name=row["name"])
    player_id = int(row["internal_entity_id"])
    if not _identity_agrees(row, name, tour) and _anchored_name(conn, player_id):
        from tennis_wc.sources.identity import terminal_canonical_id
        target = terminal_canonical_id(conn, player_id)
        canonical_name = conn.execute("SELECT name FROM players WHERE id=?", (target,)).fetchone()
        if target == player_id or not canonical_name or identity_name(canonical_name[0]) != identity_name(name):
            raise PlayerIdentityConflict("new provider spelling conflicts with an established identity", old_name=row["name"])
    # A publication key is already bound. Name popularity must not reassign it.
    if provider_name in ("composite", "official_rankings") and (
            provider_player_id.startswith("atp_pdf:") or
            provider_player_id.startswith("wta:") and provider_player_id[4:].isdigit()):
        return row, player_id
    canonical = _canonical_player_row(conn, name, tour, exclude_id=player_id)
    if canonical is not None:
        from tennis_wc.sources.identity import terminal_canonical_id
        if (identity_name(row["name"]) != identity_name(name)
                and terminal_canonical_id(conn, canonical["id"]) != terminal_canonical_id(conn, player_id)):
            raise PlayerIdentityConflict("incoming full name already identifies another player", old_name=row["name"])
        current_history = conn.execute(
            f"SELECT COUNT(*) FROM player_match_history WHERE player_id=? AND {active_clause()}",
            (player_id,),
        ).fetchone()[0]
        if (str(row["tour"] or "UNKNOWN").upper() == "UNKNOWN"
                or int(canonical["history_rows"] or 0) > int(current_history or 0)):
            from tennis_wc.sources.identity import merge_holds
            if {player_id, canonical["id"]} & merge_holds(conn):
                raise PlayerIdentityConflict("cannot rebind a player with unresolved source history")
            player_id = int(canonical["id"])
    return row, player_id


def existing_player_id(conn, provider_name: str, provider_player_id: str, name: str, tour: str) -> int | None:
    """Read-only preflight using the same choice/terminal checks as ingestion."""
    name = str(name).strip()
    tour = str(tour or "UNKNOWN").strip().upper()
    _, player_id, name = _player_choice(conn, provider_name, str(provider_player_id).strip(), name, tour)
    return _terminal_player_id(conn, player_id, name, tour) if player_id is not None else None


def get_or_create_player(
    provider_name: str,
    provider_player_id: str,
    name: str,
    tour: str,
    raw_response_id: int,
    current_rank: int | None = None,
    overall_elo: float | None = None,
    surface_elo: dict | None = None,
    *,
    connection=None, history_date=None,
) -> int:
    if not valid_player_identity(provider_player_id, name):
        raise ValueError(
            f"Refusing placeholder player identity: provider={provider_name!r} "
            f"id={provider_player_id!r} name={name!r}"
        )
    provider_player_id = str(provider_player_id).strip()
    name = str(name).strip()
    tour = str(tour or "UNKNOWN").strip().upper()
    now = utc_now()
    with nullcontext(connection) if connection is not None else get_connection() as conn:
        row, player_id, name = _player_choice(conn, provider_name, provider_player_id, name, tour)
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        live = conn.execute("SELECT internal_entity_id,entity_name FROM provider_entities WHERE provider_name=? "
                            "AND entity_type='player' AND provider_entity_id=?", (provider_name, provider_player_id)).fetchone()
        if (tuple(live) if live else None) != ((row["internal_entity_id"], row["entity_name"]) if row else None):
            raise PlayerIdentityConflict("provider player alias changed during resolution")
        if history_date and current_rank is not None and player_id is not None:
            target = _terminal_player_id(conn, player_id, name, tour)
            if has_newer_official_rank(conn, target, tour, history_date, include_day=True):
                current_rank = None
        if row:
            if player_id != int(row["internal_entity_id"]):
                conn.execute("SAVEPOINT tennis_player_alias_rebind")
                try:
                    changed = conn.execute(
                        """UPDATE provider_entities SET internal_entity_id=?, entity_name=?, updated_at=?
                        WHERE provider_name=? AND entity_type='player' AND provider_entity_id=?
                          AND internal_entity_id=? AND entity_name IS ?""",
                        (player_id, name, now, provider_name, provider_player_id,
                         row["internal_entity_id"], row["entity_name"]),
                    )
                    if changed.rowcount != 1:
                        raise PlayerIdentityConflict("provider player alias changed during resolution")
                    if (not _identity_agrees(row, name, tour, allow_middle_omission=True)
                            and _proven_merged_source_target(conn, row, name, tour) != player_id):
                        raise PlayerIdentityConflict("merge receipt changed during resolution")
                    _terminal_player_id(conn, player_id, name, tour)
                except BaseException:
                    conn.execute("ROLLBACK TO SAVEPOINT tennis_player_alias_rebind")
                    conn.execute("RELEASE SAVEPOINT tennis_player_alias_rebind")
                    raise
                else:
                    conn.execute("RELEASE SAVEPOINT tennis_player_alias_rebind")
            player_id = _terminal_player_id(conn, player_id, name, tour)
            target = conn.execute("SELECT name, tour FROM players WHERE id = ?", (player_id,)).fetchone()
            richer_name = None
            if target and _identity_agrees(target, name, tour, allow_middle_omission=True):
                old_name = target["name"]
                accents = lambda value: sum(unicodedata.combining(c) != 0 for c in unicodedata.normalize("NFD", value))
                if len(name) > len(old_name) or (len(name) == len(old_name) and accents(name) > accents(old_name)):
                    if identity_name(name) == identity_name(old_name) or not _anchored_name(conn, player_id):
                        richer_name = name
            conn.execute(
                """
                UPDATE players
                SET name = COALESCE(?, name), tour = COALESCE(NULLIF(?, 'UNKNOWN'), tour), current_rank = COALESCE(?, current_rank),
                    overall_elo = COALESCE(?, overall_elo),
                    surface_elo_json = COALESCE(?, surface_elo_json),
                    raw_response_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    richer_name,
                    tour,
                    current_rank,
                    overall_elo,
                    json.dumps(surface_elo, sort_keys=True) if surface_elo else None,
                    raw_response_id,
                    now,
                    player_id,
                ),
            )
            return _terminal_player_id(conn, player_id, name, tour)

        if player_id is not None:
            player_id = _terminal_player_id(conn, player_id, name, tour)
            conn.execute(
                """
                UPDATE players
                SET current_rank = COALESCE(?, current_rank),
                    overall_elo = COALESCE(?, overall_elo),
                    surface_elo_json = COALESCE(?, surface_elo_json),
                    raw_response_id = COALESCE(?, raw_response_id),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    current_rank,
                    overall_elo,
                    json.dumps(surface_elo, sort_keys=True) if surface_elo else None,
                    raw_response_id,
                    now,
                    player_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO provider_entities (
                    provider_name, entity_type, provider_entity_id, internal_entity_id,
                    entity_name, confidence_score, created_at, updated_at
                )
                VALUES (?, 'player', ?, ?, ?, 0.92, ?, ?)
                ON CONFLICT(provider_name, entity_type, provider_entity_id) DO UPDATE SET
                    internal_entity_id = excluded.internal_entity_id,
                    entity_name = excluded.entity_name,
                    updated_at = excluded.updated_at
                """,
                (provider_name, provider_player_id, player_id, name, now, now),
            )
            return _terminal_player_id(conn, player_id, name, tour)

        cursor = conn.execute(
            """
            INSERT INTO players (
                name, tour, current_rank, overall_elo, surface_elo_json,
                source_provider, raw_response_id, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                tour,
                current_rank,
                overall_elo,
                json.dumps(surface_elo, sort_keys=True) if surface_elo else None,
                provider_name,
                raw_response_id,
                now,
                now,
            ),
        )
        player_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO provider_entities (
                provider_name, entity_type, provider_entity_id, internal_entity_id,
                entity_name, confidence_score, created_at, updated_at
            )
            VALUES (?, 'player', ?, ?, ?, 1.0, ?, ?)
            """,
            (provider_name, provider_player_id, player_id, name, now, now),
        )
        return _terminal_player_id(conn, player_id, name, tour)


def normalise_player_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).lower()


def get_internal_entity_id(provider_name: str, entity_type: str, provider_entity_id: str) -> int | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT internal_entity_id
            FROM provider_entities
            WHERE provider_name = ? AND entity_type = ? AND provider_entity_id = ?
            """,
            (provider_name, entity_type, provider_entity_id),
        ).fetchone()
    return int(row["internal_entity_id"]) if row else None


def upsert_tournament(
    provider_name: str,
    external_id: str,
    name: str,
    tour: str,
    raw_response_id: int,
    level: str,
    surface: str | None,
    indoor_outdoor: str | None,
) -> int:
    now = utc_now()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO tournaments (name, tour, external_id, source_provider, raw_response_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_provider, external_id) DO UPDATE SET
                name = excluded.name,
                tour = excluded.tour,
                raw_response_id = excluded.raw_response_id,
                updated_at = excluded.updated_at
            RETURNING id
            """,
            (name, tour, external_id, provider_name, raw_response_id, now, now),
        )
        tournament_id = int(cursor.fetchone()["id"])
        conn.execute(
            """
            INSERT INTO tournament_levels (
                tournament_id, tour, level, surface, indoor_outdoor,
                source_provider, raw_response_id, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tournament_id, tour, source_provider) DO UPDATE SET
                level = COALESCE(NULLIF(excluded.level, 'UNKNOWN'), tournament_levels.level),
                surface = COALESCE(excluded.surface, tournament_levels.surface),
                indoor_outdoor = COALESCE(excluded.indoor_outdoor, tournament_levels.indoor_outdoor),
                raw_response_id = excluded.raw_response_id,
                updated_at = excluded.updated_at
            """,
            (tournament_id, tour, level, surface, indoor_outdoor, provider_name, raw_response_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO provider_entities (
                provider_name, entity_type, provider_entity_id, internal_entity_id,
                entity_name, confidence_score, created_at, updated_at
            )
            VALUES (?, 'tournament', ?, ?, ?, 1.0, ?, ?)
            ON CONFLICT(provider_name, entity_type, provider_entity_id) DO UPDATE SET
                internal_entity_id = excluded.internal_entity_id,
                entity_name = excluded.entity_name,
                updated_at = excluded.updated_at
            """,
            (provider_name, external_id, tournament_id, name, now, now),
        )
        return tournament_id
