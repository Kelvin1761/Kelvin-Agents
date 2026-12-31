from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from tennis_wc.store.db import get_connection
from tennis_wc.sources.raw_response_store import store_raw_response, utc_now
from tennis_wc.sources.tennisdata_tournament_index import TENNISDATA_TOURNAMENTS


CONFIRMED_METADATA_PROVIDER = "curated_tournament_metadata"
# Best-effort fallback derived from historical tennis-data.co.uk seasons. Surface
# is reliable; level can lag promotions/demotions, so this only fills gaps the
# hand-verified curated list does not cover.
TENNISDATA_METADATA_PROVIDER = "tennisdata_tournament_index"
# Last-resort tier: Sportsbet's own competition names carry the circuit level
# ("ATP Iasi Challenger", "ITF Spain Futures", "UTR Singles", "WTA Bastad
# 125K"). Level/tour only — a name never proves the surface, so surface stays
# None (honest) and the segment-risk discount for low tiers still applies.
NAME_HEURISTIC_METADATA_PROVIDER = "competition_name_heuristic"
HISTORICAL_SURFACE_PROVIDER = "historical_challenger_surface"


def _challenger_location(value: str) -> str:
    """Normalize a whole location, never a partial or fuzzy location match."""
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"\b(?:atp|challenger|qualifying|qualifiers|qualifier|quals|qual|qs|q)\b", " ", value)
    value = re.sub(r"\b(?:50|75|100|125|175)\b", " ", value)
    return " ".join(re.findall(r"[a-z]+|[0-9]+", value))


def historical_challenger_surface(conn, competition: str, tour: str, match_date: str, as_of: str | None = None) -> dict | None:
    """Exact Challenger name and tour, using only previously available prior seasons."""
    if (tour or '').upper() != 'ATP' or is_doubles_competition(competition):
        return None
    name = _challenger_location(competition)
    if not re.search(r'\bchallenger\b', competition, re.I) or not name:
        return None
    try:
        year = date.fromisoformat(match_date).year
    except (ValueError, TypeError):
        return None
    if not as_of:
        return None
    rows = conn.execute("""
        SELECT t.name, t.external_id, tl.surface, tl.raw_response_id, t.source_provider
        FROM tournaments t JOIN tournament_levels tl ON tl.tournament_id = t.id
        WHERE t.tour = 'ATP'
          AND t.source_provider IN ('jeff_sackmann', 'tennismylife_history')
          AND tl.source_provider = t.source_provider AND upper(tl.level) = 'CHALLENGER'
          AND lower(tl.surface) IN ('hard', 'clay', 'grass', 'carpet')
          AND substr(t.external_id, 1, 4) GLOB '[0-9][0-9][0-9][0-9]'
          AND CAST(substr(t.external_id, 1, 4) AS INTEGER) < ?
          AND julianday(tl.created_at) < julianday(?) AND julianday(tl.updated_at) < julianday(?)
        ORDER BY t.external_id DESC, t.source_provider
    """, (year, as_of, as_of)).fetchall()
    # An unnumbered fixture cannot be distinguished from multiple editions in one city.
    city = re.sub(r'\b[0-9]+\b', '', name).strip()
    if not re.search(r'\b[0-9]+\b', name) and any(
        re.sub(r'\b[0-9]+\b', '', _challenger_location(r['name'])).strip() == city
        and re.search(r'\b[0-9]+\b', _challenger_location(r['name'])) for r in rows
    ):
        return None
    city_rows = [r for r in rows if re.sub(r'\b[0-9]+\b', '',
                 _challenger_location(r['name'])).strip() == city]
    if not city_rows:
        return None
    latest = city_rows[0]['external_id'][:4]
    recent = [r for r in city_rows if r['external_id'][:4] == latest
              and _challenger_location(r['name']) == name]
    if not recent:
        return None
    if len({r['surface'].lower() for r in recent}) != 1:
        return None
    row = recent[0]
    return {'surface': row['surface'].lower(), 'raw_response_id': row['raw_response_id'],
            'source_url': f"{row['source_provider']}:{row['external_id']}"}


def historical_fixture_surface(conn, tournament_id: int, competition: str, tour: str,
                               match_date: str, as_of: str | None,
                               *, start_time: str | None = None) -> str | None:
    """讀返定價時已知嘅場地版本。空版本代表撤銷推斷；舊版欠日期／站名嘅表唔用。"""
    if tour not in ('ATP', 'WTA') or not as_of:
        return None
    columns = {r[1] for r in conn.execute('PRAGMA table_info(historical_fixture_surfaces)')}
    if not {'match_date', 'competition_name'} <= columns:
        return None
    row = conn.execute("""
        SELECT surface FROM historical_fixture_surfaces
        WHERE tournament_id = ? AND tour = ? AND season = substr(?, 1, 4) AND match_date = ?
          AND competition_name = ?
          AND julianday(created_at) < min(julianday(?), julianday(?))
        ORDER BY julianday(created_at) DESC, id DESC LIMIT 1
    """, (tournament_id, tour, match_date, match_date, _metadata_key(competition),
          as_of, start_time or as_of)).fetchone()
    return (row[0] or None) if row else None


def tennisdata_competition_meta(competition: str | None, tour: str | None) -> dict | None:
    """Resolve (level, surface) from the historical tennis-data index, tour-aware.

    Matches a competition to an index entry by tournament-name token-subset
    (specific) or, failing that, by city/location token-subset — but a location
    match is only trusted when every location-matched entry agrees on
    (level, surface), so multi-event cities (e.g. London) never guess. Returns
    None when nothing matches or a location is ambiguous.
    """
    tour_norm = (tour or "").upper()
    if not competition or tour_norm not in {"ATP", "WTA"}:
        return None
    if has_circuit_marker(competition):
        # "UTR Men Miami USA" location-matched Miami (ATP_1000 / WTA_1000), "ATP Challenger 75 Sydney"
        # matched Sydney (ATP_250), "ATP 250 Stockholm Doubles" matched the singles event: the index
        # holds tour-level singles only, so a name that says otherwise is never one of its entries.
        return None
    comp_tokens = set(_tokens(competition))
    if not comp_tokens:
        return None
    name_hits: list[tuple[int, str, str]] = []  # (num_name_tokens, level, surface)
    loc_hits: list[tuple[str, str]] = []        # (level, surface)
    for (entry_tour, name), (level, surface, location) in TENNISDATA_TOURNAMENTS.items():
        if entry_tour != tour_norm:
            continue
        name_tokens = set(name.split())
        if name_tokens and name_tokens <= comp_tokens:
            name_hits.append((len(name_tokens), level, surface))
            continue
        loc_tokens = set(location.split()) if location else set()
        if loc_tokens and loc_tokens <= comp_tokens:
            loc_hits.append((level, surface))
    if name_hits:
        # Most specific (most tokens) name match wins.
        _, level, surface = max(name_hits, key=lambda hit: hit[0])
        return {"tour": tour_norm, "level": level, "surface": surface}
    if loc_hits and len(set(loc_hits)) == 1:
        level, surface = loc_hits[0]
        return {"tour": tour_norm, "level": level, "surface": surface}
    return None


@dataclass(frozen=True)
class ConfirmedTournamentMeta:
    tour: str
    tournament_name: str
    level: str
    surface: str | None
    indoor_outdoor: str | None
    source_url: str
    source_note: str
    aliases: tuple[str, ...]
    valid_from: str | None = None
    valid_until: str | None = None


CONFIRMED_TOURNAMENTS: tuple[ConfirmedTournamentMeta, ...] = (
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="IEB+ Argentina Open, Buenos Aires",
        level="125",
        surface="Clay",
        indoor_outdoor=None,
        source_url="https://wtafiles.wtatennis.com/pdf/draws/2026/2052/OP.pdf",
        source_note="WTA order of play identifies Trevisan v Akli; composite 867 is a provider ID, not a WTA ID",
        aliases=("867-2026",),
        valid_from="2026-11-22",
        valid_until="2026-11-29",
    ),
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="Toray Pan Pacific Open Tennis",
        level="WTA_500",
        surface="Hard",
        indoor_outdoor="outdoor",
        source_url="https://www.wtatennis.com/tournaments/1056/tokyo/2026",
        source_note="WTA official 2026 overview; main draw October 26–November 1 only",
        aliases=("Toray Pan Pacific Open Tennis", "Toray Pan Pacific Open Tennis Tournament", "Toray Pan Pacific Open"),
        valid_from="2026-10-26",
        valid_until="2026-11-01",
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Halle",
        level="ATP_500",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://www.atptour.com/en/tournaments/halle/500/overview",
        source_note="ATP Tour tournament overview",
        aliases=("ATP Halle", "Halle", "Terra Wortmann Open", "Halle Open"),
    ),
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="WTA Berlin",
        level="WTA_500",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://www.wtatennis.com/tournament/2012/berlin",
        source_note="WTA tournament overview",
        aliases=("WTA Berlin", "Berlin Tennis Open", "Berlin Open", "German Open"),
    ),
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="WTA Nottingham",
        level="WTA_250",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://www.wtatennis.com/tournament/1080/nottingham",
        source_note="WTA tournament overview",
        aliases=("WTA Nottingham", "Nottingham Open", "Lexus Nottingham Open"),
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Nottingham Challenger",
        level="Challenger",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://www.atptour.com/en/tournaments/nottingham-3/3007/overview",
        source_note="ATP Challenger tournament overview",
        aliases=("ATP Nottingham Challenger", "Nottingham Challenger", "Nottingham Open"),
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Parma Challenger",
        level="Challenger",
        surface="Clay",
        indoor_outdoor="outdoor",
        source_url="https://www.atptour.com/en/tournaments/parma/9510/overview",
        source_note="ATP Challenger tournament overview",
        aliases=("ATP Parma Challenger", "Parma Challenger", "Emilia-Romagna Open"),
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Poznan Challenger",
        level="Challenger",
        surface="Clay",
        indoor_outdoor="outdoor",
        source_url="https://www.atptour.com/en/tournaments/poznan/786/overview",
        source_note="ATP Challenger tournament overview",
        aliases=("ATP Poznan Challenger", "Poznan Challenger", "Poznań Open", "Poznan Open"),
    ),
    # --- Grass swing (June, Wimbledon warm-up). Verified levels/surfaces. ---
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Queen's Club (HSBC Championships)",
        level="ATP_500",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://en.wikipedia.org/wiki/2025_Queen%27s_Club_Championships",
        source_note="ATP 500 grass, Queen's Club London (HSBC Championships)",
        aliases=("HSBC Championships", "Queen's Club Championships", "Queens Club Championships", "Cinch Championships", "Queens Club", "Queen's Club"),
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Mallorca Championships",
        level="ATP_250",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://www.atptour.com/en/tournaments/mallorca/9163/overview",
        source_note="ATP 250 grass, Mallorca",
        aliases=("Mallorca Championships", "Mallorca Open", "ATP Mallorca"),
    ),
    ConfirmedTournamentMeta(
        tour="ATP",
        tournament_name="ATP Eastbourne",
        level="ATP_250",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://en.wikipedia.org/wiki/2025_Eastbourne_Open",
        source_note="ATP 250 grass, Eastbourne (men)",
        aliases=("Eastbourne International", "Rothesay International", "Eastbourne Open", "ATP Eastbourne"),
    ),
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="WTA Eastbourne",
        level="WTA_500",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://en.wikipedia.org/wiki/2025_Eastbourne_Open",
        source_note="WTA 500 grass, Eastbourne (women)",
        aliases=("Eastbourne International", "Rothesay International", "Eastbourne Open", "WTA Eastbourne"),
    ),
    ConfirmedTournamentMeta(
        tour="WTA",
        tournament_name="WTA Bad Homburg",
        level="WTA_500",
        surface="Grass",
        indoor_outdoor="outdoor",
        source_url="https://en.wikipedia.org/wiki/Bad_Homburg_Open",
        source_note="WTA 500 grass, Bad Homburg",
        aliases=("Bad Homburg Open", "Bad Homburg", "WTA Bad Homburg"),
    ),
    # United Cup 2027：男女混合團體賽，ATP／WTA 各一條；level 跟 _NAME_LEVEL_RULES 嘅 TEAM_EVENT。
    # 兩地（Perth RAC Arena／Sydney Ken Rosewall Arena）室內外說法不一，indoor_outdoor 留 None。
    *(ConfirmedTournamentMeta(
        tour=tour,
        tournament_name="United Cup",
        level="TEAM_EVENT",
        surface="Hard",
        indoor_outdoor=None,
        source_url="https://www.unitedcup.com/en/about/overview",
        source_note="United Cup 2027, 1–10 Jan, Perth + Sydney, hard; also "
                    "https://atptour.com/en/news/united-cup-2027-history-draw-schedule",
        aliases=("United Cup",),
        valid_from="2027-01-01",
        valid_until="2027-01-10",
    ) for tour in ("ATP", "WTA")),
)


def _within_confirmed_dates(meta: ConfirmedTournamentMeta, match_date: str | None) -> bool:
    if meta.valid_from is None and meta.valid_until is None:
        return True
    try:
        stamp = date.fromisoformat(match_date or "")
    except (TypeError, ValueError):
        return False
    return ((meta.valid_from is None or stamp >= date.fromisoformat(meta.valid_from))
            and (meta.valid_until is None or stamp <= date.fromisoformat(meta.valid_until)))


def outside_confirmed_metadata_dates(competition: str | None, tour: str | None, match_date: str | None) -> bool:
    """Reject reuse of a persisted edition-specific row outside its dates."""
    key = _metadata_key(competition)
    scoped = [meta for meta in CONFIRMED_TOURNAMENTS
              if (meta.valid_from or meta.valid_until)
              and meta.tour == (tour or "").upper()
              and key in {_metadata_key(alias) for alias in meta.aliases}]
    return bool(scoped) and not any(_within_confirmed_dates(meta, match_date) for meta in scoped)


def curated_row_applies(conn, row, tournament_name: str | None, match_tour: str | None,
                        match_date: str | None, as_of: str | None = None) -> bool:
    """The ONE rule for reading a persisted curated tournament_levels row.

    The row is an inference tied to a tour, a tournament name/alias and an
    edition (the confirmed entry's own dated window at the match date, never the
    write date). UNKNOWN is not evidence of a tour. With ``as_of`` the row (and
    its latest surface/level change) must already exist at that timestamp.
    Shared by pricing (props) and the main-market features.
    """
    tour = (match_tour or "").upper()
    if tour not in ("ATP", "WTA") or str(row["tour"]).upper() != tour:
        return False
    entry = confirmed_competition_meta(tournament_name, tour, match_date=match_date)
    if entry is None or entry.tour.upper() != tour or entry.level != row["level"]:
        return False
    if (entry.surface or None) != (row["surface"] or None):
        return False
    if as_of:
        keys = row.keys()
        # Un-migrated (read-only, old DB) rows: COALESCE(meta_changed_at, updated_at, created_at).
        changed = (row["meta_changed_at"] if "meta_changed_at" in keys else None) or (
            row["updated_at"] if "updated_at" in keys else None) or row["created_at"]
        known_at = max(row["created_at"], changed, key=lambda v: _julian(conn, v))
        if _julian(conn, as_of) < _julian(conn, known_at):
            return False
    return True


def _julian(conn, value) -> float:
    return conn.execute("SELECT julianday(?)", (value,)).fetchone()[0] or 0.0


def confirmed_competition_meta(competition: str | None, tour: str | None = None, *, match_date: str | None = None) -> ConfirmedTournamentMeta | None:
    key = _metadata_key(competition)
    if not key:
        return None
    comp_tokens = set(_tokens(competition))
    exact: list[ConfirmedTournamentMeta] = []
    fuzzy: list[ConfirmedTournamentMeta] = []
    for meta in CONFIRMED_TOURNAMENTS:
        if not _within_confirmed_dates(meta, match_date):
            continue
        if key in {_metadata_key(alias) for alias in meta.aliases}:
            exact.append(meta)
            continue
        # Dated editions require an explicit alias; a qualifying/doubles suffix
        # must not inherit main-draw dates through generic token matching.
        if meta.valid_from or meta.valid_until:
            continue
        # Token-subset: every token of a multi-word alias appears as a token in
        # the competition name. Catches sponsor-prefixed feeds, e.g. "VANDA
        # Pharmaceuticals Berlin Tennis Open" -> alias "Berlin Tennis Open".
        # Multi-word only (>=2 tokens) so a single generic token can't false-match
        # (e.g. "Halle" must not match inside "Challenger").
        if any(len(at := set(_tokens(alias))) >= 2 and at <= comp_tokens for alias in meta.aliases):
            fuzzy.append(meta)
    tour_norm = (tour or "").upper() or None
    for bucket in (exact, fuzzy):
        if not bucket:
            continue
        if tour_norm:
            # A tour was requested: only accept a same-tour entry. Some venues run
            # an ATP and a WTA event under one name (e.g. Eastbourne ATP 250 /
            # WTA 500); never apply the wrong tour's level — prefer UNKNOWN.
            same_tour = [meta for meta in bucket if meta.tour.upper() == tour_norm]
            if same_tour:
                return same_tour[0]
            continue
        if bucket[0].level == "TEAM_EVENT" and len({meta.tour for meta in bucket}) > 1:
            return None  # 男女混合團體賽：冇 tour 就唔揀邊個，tour 要由場次自己定
        return bucket[0]
    return None


_NAME_LEVEL_RULES: tuple[tuple[str, str], ...] = (
    # (regex on the competition name, resolved level) — precision first: these
    # words are unambiguous circuit markers in Sportsbet naming.
    (r"\bchallenger\b", "CHALLENGER"),
    (r"\bitf\b|\bfutures\b", "ITF"),
    (r"\butr\b", "UTR"),
    (r"\b125k?\b", "125"),
    (r"\bdavis cup\b|\bbillie jean king cup\b|\bunited cup\b|\bhopman cup\b|\blaver cup\b", "TEAM_EVENT"),
)


def has_circuit_marker(competition: str | None) -> bool:
    """True when the name itself says it is not a tour-level singles event: doubles, or a low-tier
    marker from `_NAME_LEVEL_RULES` (team events are left alone -- the index may hold them)."""
    if not competition:
        return False
    lowered = competition.lower()
    return is_doubles_competition(competition) or any(
        re.search(pattern, lowered) for pattern, level in _NAME_LEVEL_RULES if level != "TEAM_EVENT")


def is_doubles_competition(competition: str | None) -> bool:
    """Doubles events must never enter the singles pipeline — the 'players' are
    pair labels with no Elo/history, so every model read is junk."""
    return bool(re.search(r"\bdoubles\b", competition or "", re.IGNORECASE))


def sportsbet_name_competition_meta(competition: str | None, tour: str | None) -> dict | None:
    """Resolve (tour, level) from unambiguous markers in the competition name.

    Fallback tier AFTER the curated list and the tennis-data index: it mainly
    catches the low-tier long tail (Challenger/ITF/UTR/125) that no curated
    source covers. Never resolves doubles events, and never guesses surface.
    """
    if not competition or is_doubles_competition(competition):
        return None
    lowered = competition.lower()
    level = next(
        (lvl for pattern, lvl in _NAME_LEVEL_RULES if re.search(pattern, lowered)),
        None,
    )
    if level is None:
        return None
    tour_norm = (tour or "").upper()
    if tour_norm not in {"ATP", "WTA"}:
        if re.search(r"\bwomen'?s?\b|\bladies\b|\bwta\b", lowered):
            tour_norm = "WTA"
        elif re.search(r"\bmen'?s?\b|\batp\b", lowered):
            tour_norm = "ATP"
        else:
            tour_norm = "UNKNOWN"
    return {"tour": tour_norm, "level": level, "surface": None}


def backfill_confirmed_metadata_for_date(match_date: str) -> dict:
    raw_id = store_raw_response(
        CONFIRMED_METADATA_PROVIDER,
        "/curated/tournament-metadata",
        {"date": match_date},
        [meta.__dict__ for meta in CONFIRMED_TOURNAMENTS],
        200,
        "tournament_metadata",
        match_date,
    )
    now = utc_now()
    applied = []
    with get_connection() as conn:
        infer_team_event_singles_tour(conn, match_date, now)
        tournament_rows = conn.execute(
            """
            SELECT DISTINCT t.id AS tournament_id, t.name AS tournament_name, m.tour AS match_tour
            FROM matches m
            JOIN tournaments t ON t.id = m.tournament_id
            WHERE m.match_date = ?
            ORDER BY t.name
            """,
            (match_date,),
        ).fetchall()
        for row in tournament_rows:
            name = row["tournament_name"]
            match_tour = row["match_tour"]
            evidence_raw_id = raw_id
            # Hand-verified curated list wins; the tennis-data index fills the
            # long tail of tour events the curated list does not cover.
            meta = confirmed_competition_meta(name, match_tour, match_date=match_date)
            if meta is not None:
                resolved_tour, level, surface, indoor = meta.tour, meta.level, meta.surface, meta.indoor_outdoor
                source = CONFIRMED_METADATA_PROVIDER
                source_url = meta.source_url
            else:
                td = tennisdata_competition_meta(name, match_tour)
                if td is not None:
                    resolved_tour, level, surface, indoor = td["tour"], td["level"], td["surface"], None
                    source = TENNISDATA_METADATA_PROVIDER
                    source_url = "tennis-data.co.uk historical seasons"
                else:
                    nh = sportsbet_name_competition_meta(name, match_tour)
                    if nh is None:
                        continue
                    resolved_tour, level, surface, indoor = nh["tour"], nh["level"], None, None
                    source = NAME_HEURISTIC_METADATA_PROVIDER
                    source_url = "sportsbet competition name"
                    if level == 'CHALLENGER':
                        historical = historical_challenger_surface(conn, name, resolved_tour, match_date, now)
                        # Record an empty version when evidence is absent or conflicting.
                        # This invalidates an older inference without rewriting PIT history.
                        conn.execute("""
                            INSERT INTO historical_fixture_surfaces
                              (tournament_id, tour, season, match_date, competition_name, surface, raw_response_id, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """, (int(row['tournament_id']), resolved_tour, match_date[:4], match_date, _metadata_key(name),
                              historical['surface'] if historical else '',
                              historical['raw_response_id'] if historical else raw_id, now))
            conn.execute(
                """
                INSERT INTO tournament_levels (
                    tournament_id, tour, level, surface, indoor_outdoor,
                    source_provider, raw_response_id, created_at, updated_at, meta_changed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tournament_id, tour, source_provider) DO UPDATE SET
                    meta_changed_at = CASE WHEN level IS NOT excluded.level OR surface IS NOT excluded.surface
                        THEN excluded.updated_at ELSE COALESCE(meta_changed_at, created_at) END,
                    level = excluded.level,
                    surface = excluded.surface,
                    indoor_outdoor = excluded.indoor_outdoor,
                    raw_response_id = excluded.raw_response_id,
                    updated_at = excluded.updated_at
                """,
                (
                    int(row["tournament_id"]),
                    resolved_tour,
                    level,
                    surface,
                    indoor,
                    source,
                    evidence_raw_id,
                    now,
                    now,
                    now,
                ),
            )
            if level != "TEAM_EVENT":      # 團體賽男女混合：tour 只可以逐場推斷
                conn.execute(
                    """
                    UPDATE matches
                    SET tour = ?, updated_at = ?
                    WHERE match_date = ?
                      AND tournament_id = ?
                      AND (tour IS NULL OR tour = '' OR tour = 'UNKNOWN')
                    """,
                    (resolved_tour, now, match_date, int(row["tournament_id"])),
                )
            applied.append(
                {
                    "tournament": name,
                    "tour": resolved_tour,
                    "level": level,
                    "surface": surface,
                    "source": source,
                    "source_url": source_url,
                }
            )

        qualifier_rows = conn.execute(
            """
            SELECT m.id, t.name AS tournament_name
            FROM matches m
            JOIN tournaments t ON t.id = m.tournament_id
            WHERE m.match_date = ?
              AND (m.round IS NULL OR m.round = '' OR m.round = 'UNKNOWN')
              AND lower(t.name) LIKE '%qualifier%'
            """,
            (match_date,),
        ).fetchall()
        for row in qualifier_rows:
            conn.execute("UPDATE matches SET round = 'QUALIFYING' WHERE id = ?", (int(row["id"]),))
        purged = purge_mismatched_tennisdata_levels(conn)

    audit = metadata_audit_for_date(match_date)
    return {
        "date": match_date,
        "applied": applied,
        "raw_response_id": raw_id,
        "remaining_gaps": audit["summary"],
        "rounds_from_qualifier_label": len(qualifier_rows) if "qualifier_rows" in locals() else 0,
        "purged_tennisdata_levels": purged,
    }


def infer_team_event_singles_tour(conn, match_date: str, now: str) -> int:
    """團體賽（United Cup 等）單打 tour=UNKNOWN：兩名球員官方排名 tour（`ranking_tour`）一致先用；
    唔一致／未知／雙打照舊 UNKNOWN。其他賽事唔郁。"""
    from tennis_wc.sources.identity import ranking_tour
    rows = conn.execute("""
        SELECT m.id, t.name, m.player_a_id, m.player_b_id, pa.name AS a_name, pb.name AS b_name
        FROM matches m JOIN tournaments t ON t.id = m.tournament_id
        JOIN players pa ON pa.id = m.player_a_id JOIN players pb ON pb.id = m.player_b_id
        WHERE m.match_date = ? AND (m.tour IS NULL OR m.tour = '' OR m.tour = 'UNKNOWN')
    """, (match_date,)).fetchall()
    updated = 0
    for r in rows:
        nh = sportsbet_name_competition_meta(r["name"], None)  # 名有 Doubles 會回 None
        if not nh or nh["level"] != "TEAM_EVENT" or "/" in f"{r['a_name'] or ''}{r['b_name'] or ''}":
            continue
        tours = {ranking_tour(conn, r["player_a_id"]), ranking_tour(conn, r["player_b_id"])}
        if len(tours) == 1 and tours <= {"ATP", "WTA"}:
            conn.execute("UPDATE matches SET tour = ?, updated_at = ? WHERE id = ?", (tours.pop(), now, r["id"]))
            updated += 1
    return updated


def purge_mismatched_tennisdata_levels(conn) -> int:
    """Delete tennis-data index level rows written for names that carry a circuit marker.

    Before 2026-11-26 the index location-matched e.g. "UTR Men Miami USA" to Miami (ATP_1000), and
    both readers (feature_builder prefers a row with a surface; props takes the newest row) picked
    that row over the correct name-heuristic one. Idempotent; the right row is rewritten by the
    same backfill from the name heuristic.
    """
    rows = conn.execute(
        """
        SELECT tl.id, t.name FROM tournament_levels tl JOIN tournaments t ON t.id = tl.tournament_id
        WHERE tl.source_provider = ?
          -- never leave a tournament/tour without any level row (feature_builder raises on none)
          AND EXISTS (SELECT 1 FROM tournament_levels o WHERE o.tournament_id = tl.tournament_id
                      AND o.tour = tl.tour AND o.source_provider != tl.source_provider)
        """,
        (TENNISDATA_METADATA_PROVIDER,),
    ).fetchall()
    stale = [int(r[0]) for r in rows if has_circuit_marker(r[1])]
    for start in range(0, len(stale), 500):
        chunk = stale[start:start + 500]
        conn.execute(f"DELETE FROM tournament_levels WHERE id IN ({','.join('?' * len(chunk))})", chunk)
    return len(stale)


def metadata_audit_for_date(match_date: str) -> dict:
    with get_connection() as conn:
        rows = conn.execute(
            """
            WITH BestLevels AS (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY tournament_id, tour
                           ORDER BY
                               (source_provider = ?) DESC,
                               (level IS NOT NULL AND level != '' AND level != 'UNKNOWN' AND level != '未確認') DESC,
                               (surface IS NOT NULL AND surface != '') DESC,
                               id DESC
                       ) AS rn
                FROM tournament_levels
            )
            SELECT
                m.id AS match_id,
                t.name AS tournament,
                p1.name || ' vs ' || p2.name AS match,
                m.round,
                m.tour,
                tl.level,
                tl.surface,
                tl.source_provider AS metadata_source
            FROM matches m
            JOIN tournaments t ON t.id = m.tournament_id
            JOIN players p1 ON p1.id = m.player_a_id
            JOIN players p2 ON p2.id = m.player_b_id
            LEFT JOIN BestLevels tl ON tl.tournament_id = m.tournament_id AND tl.tour = m.tour AND tl.rn = 1
            WHERE m.match_date = ?
            ORDER BY t.name, p1.name, p2.name
            """,
            (CONFIRMED_METADATA_PROVIDER, match_date),
        ).fetchall()
    gaps = []
    summary = {"matches": len(rows), "missing_level": 0, "missing_surface": 0, "missing_round": 0}
    for row in rows:
        missing = []
        reliable_tournament_metadata = row["metadata_source"] in {CONFIRMED_METADATA_PROVIDER, TENNISDATA_METADATA_PROVIDER}
        if row["metadata_source"] == CONFIRMED_METADATA_PROVIDER and outside_confirmed_metadata_dates(
            row["tournament"], row["tour"], match_date
        ):
            reliable_tournament_metadata = False
        if not reliable_tournament_metadata or not _is_filled(row["level"]):
            missing.append("level")
            summary["missing_level"] += 1
        if not reliable_tournament_metadata or not _is_filled(row["surface"]):
            missing.append("surface")
            summary["missing_surface"] += 1
        if not _is_filled(row["round"]):
            missing.append("round")
            summary["missing_round"] += 1
        if missing:
            gaps.append(
                {
                    "match_id": row["match_id"],
                    "tournament": row["tournament"],
                    "match": row["match"],
                    "missing": missing,
                    "level": row["level"],
                    "surface": row["surface"],
                    "round": row["round"],
                    "metadata_source": row["metadata_source"],
                }
            )
    return {"date": match_date, "summary": summary, "gaps": gaps}


def _metadata_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _tokens(value: str | None) -> list[str]:
    return [token for token in re.split(r"[^a-z0-9]+", str(value or "").lower()) if token]


def _is_filled(value: object) -> bool:
    if value is None:
        return False
    text = str(value).strip()
    return bool(text) and text.upper() not in {"UNKNOWN", "N/A"} and text != "未確認"
