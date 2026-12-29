"""Narrow identity corrections authorized by a dated official singles ranking."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from tennis_wc.sources.entity_mapping import PlayerIdentityConflict, valid_player_identity
from tennis_wc.sources.identity import ensure_identity_schema, terminal_canonical_id
from tennis_wc.sources.name_matching import normalise_player_name as norm
from tennis_wc.sources.providers.official_ranking_provider import _name_key
from tennis_wc.sources.ranking_dates import ATP_PDF as ATP, WTA_API as WTA, OFFICIAL_SOURCES, normalise_ranking_date
from tennis_wc.store.payload_archive import read_payload


def authority(row):
    raw = row.get("raw") or {}
    key, name = str(row.get("player_id")), row.get("player_name")
    if not isinstance(raw, dict) or not valid_player_identity(key, name):
        return None
    if row["tour"] == "WTA" and raw.get("source") == WTA:
        numeric = str(raw.get("player_id", ""))
        if numeric.isascii() and numeric.isdigit() and key == "wta:" + numeric:
            return WTA
    if row["tour"] == "ATP" and raw.get("source") == ATP and key == "atp_pdf:" + _name_key(name):
        return ATP
    return None


@dataclass(frozen=True)
class Correction:
    player_id: int
    old_name: str
    name: str
    old_tour: str
    tour: str
    previous_alias: str | None = None


def latest_publication(conn, reader, tour, as_of):
    """Find the latest stored official snapshot available on or before the requested day."""
    source = ATP if tour == "ATP" else WTA
    best, best_day = None, None
    for provider, rid, fetched in conn.execute("""SELECT provider_name,id,fetched_at FROM raw_api_responses WHERE endpoint='/rankings'
            AND entity_external_id=? AND status_code=200 AND provider_name IN ('composite','official_rankings')
            ORDER BY fetched_at DESC,id DESC""", (tour,)):
        capture_day = normalise_ranking_date(str(fetched)[:10])
        if best_day and capture_day and capture_day < best_day:
            break
        stored = conn.execute("SELECT response_json FROM raw_api_responses WHERE id=?", (rid,)).fetchone()[0]
        body = read_payload(conn, "raw_response", rid, stored)
        if not body:
            continue
        rows = json.loads(body)
        if not isinstance(rows, list) or not rows or (rows[0].get("raw") or {}).get("source") != source:
            continue
        day = normalise_ranking_date(rows[0].get("ranking_date"))
        if not day or day > as_of or best_day and day <= best_day or capture_day and day > capture_day:
            continue
        if not reader.receipt_issue(rid, source, day):
            best, best_day = (provider, rid, rows), day
            if day == as_of:
                break
    return best


def _prior_numeric_name(conn, provider, row, target, old, reader):
    # Even a provider mapping can have been rebound. Require an independent
    # earlier /rankings publication on the player's own ranking history.
    receipts = conn.execute(
        """SELECT DISTINCT r.id, r.fetched_at FROM rankings_history h JOIN raw_api_responses r ON r.id=h.raw_response_id
           WHERE h.player_id=? AND h.tour='WTA' AND r.provider_name=? AND r.endpoint='/rankings'
           AND r.status_code=200 ORDER BY r.id DESC""", (target, provider))
    for rid, fetched in receipts:
        stored = conn.execute("SELECT response_json FROM raw_api_responses WHERE id=?", (rid,)).fetchone()[0]
        body = read_payload(conn, "raw_response", rid, stored)
        if not body:
            continue
        items = json.loads(body)
        if not isinstance(items, list):
            continue
        hits = [x for x in items if isinstance(x, dict) and x.get("player_id") == row["player_id"]]
        if len(hits) != 1:
            continue
        item = hits[0]
        when = normalise_ranking_date(item.get("ranking_date"))
        if authority(item) != WTA or not when or when >= row["ranking_date"] or norm(item["player_name"]) != old:
            continue
        if not reader.receipt_issue(rid, WTA, when):
            return True
        # Older WTA snapshots omitted the publication timestamp. A prior
        # capture proves the name on that number, never the rank's effective date.
        captured = normalise_ranking_date(str(fetched)[:10])
        raw = item["raw"]
        if ("source_ranking_date" not in raw and "ranked_at" not in raw
                and captured and when <= captured < row["ranking_date"]):
            return True
    return False


def check_family(conn, player, tour, key):
    target = player["id"]
    # Check the source rows as well as the survivor, including chained merges.
    family = [target]
    if "canonical_player_id" in player.keys():
        family = [r[0] for r in conn.execute(
            """WITH RECURSIVE f(id) AS (VALUES(?) UNION SELECT p.id FROM players p JOIN f
               ON p.canonical_player_id=f.id) SELECT id FROM f""", (target,))]
    binds = ",".join("?" for _ in family)
    if conn.execute(f"""SELECT 1 FROM rankings_history WHERE player_id IN ({binds})
            AND tour<>? AND source_provider IN (?,?,?,?) LIMIT 1""", (*family, tour, *OFFICIAL_SOURCES)).fetchone():
        raise PlayerIdentityConflict("opposing official ranking on this identity")
    for (other,) in conn.execute(f"""SELECT provider_entity_id FROM provider_entities
            WHERE entity_type='player' AND internal_entity_id IN ({binds})
            AND (provider_entity_id LIKE 'atp_pdf:%' OR provider_entity_id LIKE 'wta:%')""", family):
        if (tour == "WTA" and other.startswith("atp_pdf:")
                or tour == "ATP" and other.startswith("wta:") and other[4:].isdigit()
                or tour == "WTA" and other.startswith("wta:") and other[4:].isdigit() and other != key):
            raise PlayerIdentityConflict("another official provider key on this identity")
    return family


def verify_merge_path(conn, start, target, allowed):
    """Merged identities require the original receipt and a surviving merge alias."""
    current = start
    for _ in range(16):
        if current == target:
            return
        p = conn.execute("SELECT name,canonical_player_id FROM players WHERE id=?", (current,)).fetchone()
        log = conn.execute("SELECT * FROM player_merge_log WHERE duplicate_id=? ORDER BY id DESC LIMIT 1",
                           (current,)).fetchone()
        if (not p or not log or p[1] != log["canonical_player_id"] or norm(p[0]) not in allowed
                or norm(log["duplicate_name"]) not in allowed or norm(log["canonical_name"]) not in allowed):
            raise PlayerIdentityConflict("missing or conflicting original merge receipt")
        try:
            datetime.fromisoformat(str(log["merged_at"]).replace("Z", "+00:00"))
        except ValueError as exc:
            raise PlayerIdentityConflict("invalid merge receipt timestamp") from exc
        alias = conn.execute("SELECT canonical_player_id,source FROM player_aliases WHERE alias_norm=?",
                             (norm(log["canonical_name"]),)).fetchone()
        if not alias or alias[1] not in ("merge", "official_ranking") or terminal_canonical_id(conn, alias[0]) != target:
            raise PlayerIdentityConflict("missing or conflicting original merge alias")
        current = p[1]
    raise PlayerIdentityConflict("invalid official merge chain")


def correction(conn, provider, row, reader, raw_id):
    """Read only. Called for exceptional rows, rechecked under the write lock."""
    source = authority(row)
    if not source or provider not in ("composite", "official_rankings"):
        return None
    if reader.receipt_issue(raw_id, source, row["ranking_date"]):
        raise PlayerIdentityConflict("official identity receipt unavailable or inconsistent")
    name, tour, key = row["player_name"], row["tour"], row["player_id"]
    mapped = conn.execute(
        """SELECT internal_entity_id,entity_name FROM provider_entities
           WHERE provider_name=? AND entity_type='player' AND provider_entity_id=?""",
        (provider, key)).fetchone()
    if mapped:
        ids = [mapped[0]]
    else:
        ids = [r[0] for r in conn.execute("SELECT id FROM players WHERE lower(trim(name))=lower(trim(?))", (name,))]
    targets = {terminal_canonical_id(conn, pid) for pid in ids}
    if not targets:
        return None
    if len(targets) != 1:
        raise PlayerIdentityConflict("ambiguous official ranking identity")
    target, = targets
    player = conn.execute("SELECT * FROM players WHERE id=?", (target,)).fetchone()
    if not player or dict(player).get("canonical_player_id") is not None:
        raise PlayerIdentityConflict("invalid official ranking merge target")
    old, new = norm(player["name"]), norm(name)
    if len(new.split()) < 2 or len(old.split()) < 2:
        raise PlayerIdentityConflict("official correction requires a full name")
    # A numeric key can prove a rename. A name-derived PDF key cannot.
    if new != old:
        if source != WTA or not mapped or norm(mapped[1]) not in (old, new):
            raise PlayerIdentityConflict("official name disagrees with target")
        for candidate in conn.execute("SELECT * FROM players WHERE lower(trim(name))=lower(trim(?))", (name,)):
            if terminal_canonical_id(conn, candidate["id"]) != target:
                check_family(conn, candidate, tour, key)
        # A changed given name on a merged row that already disagrees with
        # the mapped name is unresolved (e.g. Hyojoo / Sunam Jeong).
        origin = conn.execute("SELECT name FROM players WHERE id=?", (mapped[0],)).fetchone()
        if (norm(origin[0]) != old and old.replace(" ", "") != new.replace(" ", "")
                and old.split()[0] != new.split()[0]):
            raise PlayerIdentityConflict("conflicting given names on merged ranking identity")
        if old.replace(" ", "") != new.replace(" ", "") and not _prior_numeric_name(conn, provider, row, target, old, reader):
            raise PlayerIdentityConflict("no earlier official numeric id and full name")
    for origin_id in ids:
        verify_merge_path(conn, origin_id, target, {old, new, norm(mapped[1]) if mapped else old})
    if player["tour"] not in (tour, "UNKNOWN") and old != new:
        raise PlayerIdentityConflict("tour correction requires the same full name")
    if any(len(t) == 1 for t in new.split()) and player["tour"] not in (tour, "UNKNOWN"):
        raise PlayerIdentityConflict("tour correction requires unabbreviated name")
    previous_alias = None
    if mapped and new == old and norm(mapped[1]).replace(" ", "") != old.replace(" ", ""):
        if source != WTA or not _prior_numeric_name(conn, provider, row, target, norm(mapped[1]), reader):
            raise PlayerIdentityConflict("provider name contradicts official target")
        previous_alias = mapped[1]
    if player["tour"] != tour:
        opposite = "ATP" if tour == "WTA" else "WTA"
        cache = getattr(reader, "opposite_official_names", {})
        book_key = (opposite, row["ranking_date"])
        if book_key not in cache:
            book = latest_publication(conn, reader, opposite, row["ranking_date"])
            cache[book_key] = {norm(x["player_name"]) for x in book[2] if authority(x)} if book else set()
            reader.opposite_official_names = cache
        if new in cache[book_key] or old in cache[book_key]:
            raise PlayerIdentityConflict("both official tours publish this full name")
    family = check_family(conn, player, tour, key)
    binds = ",".join("?" for _ in family)
    if old != new and conn.execute(f"""SELECT 1 FROM rankings_history WHERE player_id IN ({binds})
            AND source_provider=? AND ranking_date>=? LIMIT 1""", (*family, source, row["ranking_date"])).fetchone():
        raise PlayerIdentityConflict("rename would replace an equal or newer official publication")
    if (old != new or previous_alias) and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='player_aliases'").fetchone():
        alias = norm(previous_alias) if previous_alias else old
        owner = conn.execute("SELECT canonical_player_id FROM player_aliases WHERE alias_norm=?", (alias,)).fetchone()
        if owner and terminal_canonical_id(conn, owner[0]) != target:
            raise PlayerIdentityConflict("old name belongs to another identity")
    return Correction(target, player["name"], name if old != new else player["name"], player["tour"], tour, previous_alias)


def apply_correction(conn, change, provider, key, now):
    if not conn.in_transaction:
        raise RuntimeError("identity correction requires a transaction")
    if change.old_name != change.name or change.previous_alias:
        ensure_identity_schema(conn)
        alias = norm(change.previous_alias or change.old_name)
        conn.execute("""INSERT INTO player_aliases(alias_norm,canonical_player_id,source,created_at)
            VALUES (?,?,'official_ranking',?) ON CONFLICT(alias_norm) DO UPDATE SET
            canonical_player_id=excluded.canonical_player_id, source=excluded.source""", (alias, change.player_id, now))
    conn.execute("UPDATE players SET name=?,tour=?,updated_at=? WHERE id=?",
                 (change.name, change.tour, now, change.player_id))
    conn.execute("""INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,
        entity_name,confidence_score,created_at,updated_at) VALUES (?,'player',?,?,?,1,?,?)
        ON CONFLICT(provider_name,entity_type,provider_entity_id) DO UPDATE SET internal_entity_id=excluded.internal_entity_id,
        entity_name=excluded.entity_name,updated_at=excluded.updated_at""",
                 (provider, key, change.player_id, change.name, now, now))
