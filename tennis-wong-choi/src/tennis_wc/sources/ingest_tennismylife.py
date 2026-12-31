from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from io import StringIO
from urllib.request import Request, urlopen

from tennis_wc.store.db import get_connection
from tennis_wc.model.features.common import utc_now
from tennis_wc.sources.name_matching import match_pair_score


PROVIDER_NAME = "tennismylife"
MANIFEST_URL = "https://stats.tennismylife.org/api/data-files"


def ingest_tennismylife_results(start_date: str, end_date: str | None = None) -> dict:
    end_date = end_date or start_date
    wanted_dates = _date_range(start_date, end_date)
    manifest = _download_json(MANIFEST_URL)
    files = _candidate_files(manifest.get("files", []), wanted_dates)
    summary = {"files": 0, "rows_seen": 0, "results_imported": 0, "unmatched_rows": 0, "errors": []}
    # All files are matched together: the same pair can appear once in the
    # ongoing file and once in the yearly file (two different events inside
    # one tournament window), and that clash is only visible across files.
    all_rows: list[dict] = []
    for file_info in files:
        try:
            all_rows.extend(_download_csv(file_info["url"]))
        except Exception as exc:
            summary["errors"].append({"file": file_info.get("name"), "error": str(exc)})
            continue
        summary["files"] += 1
    report: dict = {}
    imported, unmatched, seen, adjacent_seen = _store_rows(all_rows, wanted_dates, report, complete=not summary["errors"])
    summary["rows_seen"] = seen
    summary["lookup_rows_seen"] = seen + adjacent_seen
    summary["adjacent_rows_seen"] = adjacent_seen
    summary["results_imported"] = imported
    summary["unmatched_rows"] = unmatched
    summary["conflicting_fixtures"] = report.get("conflicts", [])
    summary["tournament_name_warnings"] = report.get("tournament_name_warnings", [])
    return summary


def _download_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": "TennisWongChoi/0.1"})
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _download_csv(url: str) -> list[dict]:
    request = Request(url, headers={"User-Agent": "TennisWongChoi/0.1"})
    with urlopen(request, timeout=30) as response:
        text = response.read().decode("utf-8-sig")
    return list(csv.DictReader(StringIO(text)))


def _candidate_files(files: list[dict], wanted_dates: set[str]) -> list[dict]:
    years = {str((date.fromisoformat(item) + timedelta(days=offset)).year)
             for item in wanted_dates for offset in (-TOURNAMENT_WINDOW_DAYS, 0, 1)}
    candidates = []
    for file_info in files:
        name = str(file_info.get("name") or "")
        if _is_live_candidate(name) or any(_is_year_candidate(name, year) for year in years):
            candidates.append(file_info)
    return candidates


def _is_live_candidate(name: str) -> bool:
    lower = name.lower()
    # wta_ongoing_tourneys.csv was published all along and simply never read,
    # so in-progress WTA tournaments had no live result feed at all -- the
    # yearly WTA file only lands once an event is over.  Nothing errored; the
    # rows just never arrived.
    return lower in {
        "ongoing_tourneys.csv",
        "challenger_ongoing_tourneys.csv",
        "wta_ongoing_tourneys.csv",
    }


def _is_year_candidate(name: str, year: str) -> bool:
    lower = name.lower()
    return (
        lower == f"{year}.csv"
        or lower == f"{year}_challenger.csv"
        or lower.endswith(f"{year}_atp_quali.csv")
        or lower.endswith(f"{year}_wta_quali.csv")
        or lower.endswith(f"{year}_wta.csv")
        or lower.endswith(f"{year}_itf.csv")
    )


def _store_rows(rows: list[dict], wanted_dates: set[str], report: dict | None = None, *, complete: bool = False) -> tuple[int, int, int, int]:
    now = utc_now()
    imported = 0
    unmatched = 0
    seen = 0
    adjacent_seen = 0
    report = report if report is not None else {}
    conflicts = report.setdefault("conflicts", [])
    warnings = report.setdefault("tournament_name_warnings", [])
    # fixture id -> {source row identity -> (row, fixture, direction)}
    claims: dict[int, dict[tuple, tuple]] = {}
    with get_connection() as conn:
        _ensure_score_column(conn)
        fixtures = _fixtures_for_dates(conn, wanted_dates)
        for row in rows:
            csv_match_date = _csv_date(row.get("tourney_date"))
            if not _in_tournament_window(csv_match_date, wanted_dates):
                continue
            if csv_match_date in wanted_dates:
                seen += 1
            else:
                adjacent_seen += 1
            match = _match_by_names_for_dates(
                conn, wanted_dates, row.get("winner_name"), row.get("loser_name"),
                fixtures=fixtures, source_row=row,
            )
            if not match:
                unmatched += 1
                continue
            _, direction = match_pair_score(row.get("winner_name"), row.get("loser_name"), match["player_a_name"], match["player_b_name"])
            if direction is None:
                unmatched += 1
                continue
            claims.setdefault(match["id"], {})[_row_identity(row)] = (row, match, direction)
        for match_id, by_identity in claims.items():
            candidates = list(by_identity.values())
            previous_row = conn.execute(
                "SELECT score_json FROM match_results WHERE match_id=? AND source_provider=?",
                (match_id, PROVIDER_NAME),
            ).fetchone()
            try:
                previous_payload = json.loads(previous_row["score_json"] or "{}") if previous_row else {}
            except (ValueError, TypeError):
                previous_payload = {}
            prior_source = previous_payload.get("source_match") if isinstance(previous_payload, dict) else None
            disputed = previous_payload.get("disputed_tml_rows", []) if isinstance(previous_payload, dict) else []
            resolved = bool(complete and disputed and all(
                len({(_row_identity(new), new.get("tourney_date")) for new in rows
                     if _same_disputed_match(old, new)}) == 1 for old in disputed
            ))
            if resolved:
                prior_source = None
            # Resolve the current batch first, so rejected alternatives do not
            # conflict with the same confirmed match on every subsequent run.
            if len(candidates) > 1:
                aliased = [item for item in candidates if _tournament_alias_agrees(item[0], item[1]) is True]
                if len(aliased) == 1:
                    unmatched += len(candidates) - 1
                    candidates = aliased
            cross_batch_conflict = False
            if prior_source:
                for row, _, _ in candidates:
                    old_id, new_id = prior_source.get("tourney_id"), row.get("tourney_id")
                    old_date, new_date = prior_source.get("tourney_date"), row.get("tourney_date")
                    from tennis_wc.model.features.round_labels import normalise_round
                    old_round = normalise_round(prior_source.get("round"))
                    same_knockout = _same_identified_match(prior_source, row)
                    old_num, new_num = prior_source.get("match_num"), row.get("match_num")
                    if ((old_id and new_id and old_id != new_id)
                            or (old_num and new_num and old_num != new_num)
                            or (old_date and new_date and old_date != new_date and not same_knockout)
                            or _rounds_conflict(prior_source.get("round"), row.get("round"))):
                        cross_batch_conflict = True
                        break
                if cross_batch_conflict and len(candidates) == 1:
                    candidates.append((prior_source, candidates[0][1], candidates[0][2]))
            if len(candidates) > 1:
                # Two different source matches for the same pair inside one
                # tournament window (a rematch, or the same match with two
                # scores). Only a confirmed tournament alias may break the tie;
                # otherwise refuse rather than settle on the wrong one.
                aliased = [item for item in candidates if _tournament_alias_agrees(item[0], item[1]) is True]
                if cross_batch_conflict or len(aliased) != 1:
                    unmatched += len(candidates)
                    conflicts.append({
                        "match_id": match_id,
                        "source_rows": [
                            {key: item[0].get(key) for key in ("tourney_id", "match_num", "tourney_date", "tourney_name", "round", "winner_name", "loser_name", "score")}
                            for item in candidates
                        ],
                    })
                    previous = conn.execute(
                        "SELECT winner_player_id, score_json FROM match_results WHERE match_id=? AND source_provider=?",
                        (match_id, PROVIDER_NAME),
                    ).fetchone()
                    evidence = {"source_conflict": True, "disputed_tml_rows": conflicts[-1]["source_rows"]}
                    if prior_source:
                        evidence["source_match"] = prior_source
                    if previous:
                        old_score = previous["score_json"]
                        try:
                            old_payload = json.loads(old_score or "{}")
                        except (ValueError, TypeError):
                            old_payload = {}
                        if isinstance(old_payload, dict) and old_payload.get("source_conflict"):
                            evidence["previous_result"] = old_payload.get("previous_result")
                        else:
                            evidence["previous_result"] = dict(previous)
                    conn.execute(
                        """INSERT INTO match_results (match_id, winner_player_id, score_json, source_provider, raw_response_id, created_at)
                           VALUES (?, ?, ?, ?, NULL, ?)
                           ON CONFLICT(match_id, source_provider) DO UPDATE SET
                           winner_player_id=excluded.winner_player_id, score_json=excluded.score_json, created_at=excluded.created_at""",
                        (match_id, previous["winner_player_id"] if previous else
                         candidates[0][1]["player_a_id" if candidates[0][2] == "direct" else "player_b_id"],
                         json.dumps(evidence, sort_keys=True), PROVIDER_NAME, now),
                    )
                    continue
                unmatched += len(candidates) - 1
                candidates = aliased
            row, match, direction = candidates[0]
            previous = conn.execute(
                "SELECT score_json FROM match_results WHERE match_id=? AND source_provider=?",
                (match_id, PROVIDER_NAME),
            ).fetchone()
            if previous:
                try:
                    old_payload = json.loads(previous["score_json"] or "{}")
                except (ValueError, TypeError):
                    old_payload = {}
                if isinstance(old_payload, dict) and old_payload.get("source_conflict") and len(by_identity) == 1 and not resolved:
                    unmatched += 1
                    conflicts.append({"match_id": match_id, "source_rows": old_payload.get("disputed_tml_rows", [])})
                    continue
            if not _tournament_names_look_alike(row, match):
                # Sportsbet labels ("ATP Halle", sponsor titles) and TML names
                # ("Halle") differ routinely and no complete alias table
                # exists; date window + both players + round already placed
                # this row, so a name mismatch is reported, never blocking.
                warnings.append({
                    "match_id": match["id"],
                    "fixture_tournament": match["tournament_name"],
                    "source_tournament": row.get("tourney_name"),
                })
            winner_player_id = match["player_a_id"] if direction == "direct" else match["player_b_id"]
            payload = _score_payload(row, match)
            payload["source_match"] = {key: row.get(key) for key in (
                "tourney_id", "match_num", "tourney_date", "tourney_name", "round", "winner_name", "loser_name", "score"
            )}
            score_json = json.dumps(payload, sort_keys=True)
            conn.execute(
                """
                INSERT INTO match_results (match_id, winner_player_id, score_json, source_provider, raw_response_id, created_at)
                VALUES (?, ?, ?, ?, NULL, ?)
                ON CONFLICT(match_id, source_provider) DO UPDATE SET
                    winner_player_id = excluded.winner_player_id,
                    score_json = excluded.score_json,
                    created_at = excluded.created_at
                """,
                (match["id"], winner_player_id, score_json, PROVIDER_NAME, now),
            )
            imported += 1
    return imported, unmatched, seen, adjacent_seen


# The CSV keys every row by the TOURNAMENT START date, not the date the match
# was played, so a one-day window only ever admits the opening rounds. Of 18
# pending ace fixtures found in 2026_wta.csv on 2026-08-09, exactly 2 fell
# inside the old +/-1 day window; the rest sat 2 to 10 days into their event
# and were silently skipped, which is why player_aces had 65 outcomes after
# months of running. Grand slams run 14 days, so allow a fortnight and a bit.
TOURNAMENT_WINDOW_DAYS = 20


def _in_tournament_window(csv_date: str | None, wanted_dates: set[str]) -> bool:
    """True when a match on one of ``wanted_dates`` could belong to this event."""
    if not csv_date:
        return False
    try:
        start = date.fromisoformat(csv_date)
    except ValueError:
        return False
    for item in wanted_dates:
        try:
            offset = (date.fromisoformat(item) - start).days
        except ValueError:
            continue
        # One day before covers a fixture dated in a timezone ahead of the feed.
        if -1 <= offset <= TOURNAMENT_WINDOW_DAYS:
            return True
    return False


def _score_payload(row: dict, match: dict) -> dict:
    _, direction = match_pair_score(row.get("winner_name"), row.get("loser_name"), match["player_a_name"], match["player_b_name"])
    if direction is None:
        raise ValueError("Cannot orient unmatched player pair")
    winner_is_a = direction == "direct"
    loser_is_a = direction == "swapped"
    sets = _sets(row.get("score"), winner_is_a)
    payload = _score_summary(sets)
    payload.update(
        {
            "player_a_aces": _int_or_none(row.get("w_ace" if winner_is_a else "l_ace" if loser_is_a else "")),
            "player_b_aces": _int_or_none(row.get("l_ace" if winner_is_a else "w_ace" if loser_is_a else "")),
            "player_a_double_faults": _int_or_none(row.get("w_df" if winner_is_a else "l_df" if loser_is_a else "")),
            "player_b_double_faults": _int_or_none(row.get("l_df" if winner_is_a else "w_df" if loser_is_a else "")),
            "player_a_bp_saved": _int_or_none(row.get("w_bpSaved" if winner_is_a else "l_bpSaved" if loser_is_a else "")),
            "player_b_bp_saved": _int_or_none(row.get("l_bpSaved" if winner_is_a else "w_bpSaved" if loser_is_a else "")),
            "player_a_bp_faced": _int_or_none(row.get("w_bpFaced" if winner_is_a else "l_bpFaced" if loser_is_a else "")),
            "player_b_bp_faced": _int_or_none(row.get("l_bpFaced" if winner_is_a else "w_bpFaced" if loser_is_a else "")),
            # `or` and not a plain assignment: `_score_summary` has already
            # set this True for a scoreline that cannot have happened (a
            # completed match cannot end level on sets), and an unconditional
            # overwrite here silently undid that guard two lines after it was
            # written. Four rows reached the database reading sets 0-0 with
            # `retired: false`, which is the exact state the summary exists to
            # prevent -- they tripped the critical `impossible_scoreline` check
            # and were saved from grading real bets only by the separate
            # `incomplete_scoreline` flag, which happens not to be in this dict.
            "retired": _is_retired_score(row.get("score")) or bool(payload.get("retired")),
            "source": PROVIDER_NAME,
        }
    )
    return payload


def _score_summary(sets: list[dict]) -> dict:
    a_sets = sum(1 for item in sets if item["player_a_games"] > item["player_b_games"])
    b_sets = sum(1 for item in sets if item["player_b_games"] > item["player_a_games"])
    summary = {
        "player_a_sets": a_sets,
        "player_b_sets": b_sets,
        "total_sets": len(sets),
        "player_a_games": sum(item["player_a_games"] for item in sets),
        "player_b_games": sum(item["player_b_games"] for item in sets),
        "sets": sets,
    }
    # A completed match cannot end level on sets. An unparseable score string
    # produced 0-0, and a walkover or mid-match retirement produced 1-1 or 0-0,
    # and all of them were stored as finished: 9 such results existed and 22
    # props had been graded against them -- a prop settled on a scoreline that
    # never happened is worse than one left pending. Flag them so settlement
    # voids rather than grades.
    if a_sets == b_sets:
        summary["retired"] = True
        summary["incomplete_scoreline"] = True
    return summary


def _sets(score: str | None, winner_is_player_a: bool) -> list[dict]:
    if not score:
        return []
    parsed = []
    for token in str(score).split():
        if token.upper() in {"RET", "W/O", "DEF"}:
            continue
        parts = token.split("(")[0].split("-")
        if len(parts) != 2:
            continue
        try:
            winner_games = int(parts[0])
            loser_games = int(parts[1])
        except ValueError:
            continue
        parsed.append(
            {
                "player_a_games": winner_games if winner_is_player_a else loser_games,
                "player_b_games": loser_games if winner_is_player_a else winner_games,
            }
        )
    return parsed


def _is_retired_score(score: str | None) -> bool:
    return "RET" in str(score or "").upper().split()


def _match_by_names(conn, match_date: str, player_name: str | None, opponent_name: str | None):
    return _match_by_names_for_dates(conn, {match_date}, player_name, opponent_name)


def _fixtures_for_dates(conn, match_dates: set[str]) -> list:
    """Fixtures on the wanted dates, fetched once per import.

    The tournament window admits far more CSV rows than the old one-day filter,
    and re-running this query per row made the import quadratic enough to time
    out on a season backfill.
    """
    return _match_by_names_for_dates(conn, match_dates, None, None, fixtures_only=True)


def _rounds_conflict(first, second, draw_size=None):
    from tennis_wc.model.features.round_labels import normalise_round

    ordinal_rounds = {f"R{number}" for number in range(1, 8)}

    def classify(value):
        text = str(value or "").strip().upper()
        if text in {"RR", "GROUP STAGE"}:
            return "RR"
        if text.startswith("QUALIFYING"):
            return "QUALIFYING"
        if text.startswith("ROUND ") and "R" + text[6:] in ordinal_rounds:
            return "R" + text[6:]
        if text in {"Q1", "Q2", "Q3"} | ordinal_rounds:
            return text
        return normalise_round(value)

    a, b = classify(first), classify(second)
    try:
        size = int(draw_size)
    except (TypeError, ValueError):
        size = 0
    if 2 <= size <= 128:
        bracket = 1 << (size - 1).bit_length()
        remaining = {"F": 2, "SF": 4, "QF": 8, "R16": 16, "R32": 32, "R64": 64, "R128": 128}
        if a in remaining and b in ordinal_rounds:
            return remaining[a] != bracket >> (int(b[1:]) - 1)
    if "UNKNOWN" in (a, b):
        return False
    qualifying = {"QUALIFYING", "Q1", "Q2", "Q3"}
    if a in qualifying and b in qualifying and "QUALIFYING" in (a, b):
        return False
    # 'Round 1' is an ordinal; R32 depends on draw size, so they cannot
    # safely be compared, but both are known to be main draw.
    if a in ordinal_rounds or b in ordinal_rounds:
        return (a in qualifying) != (b in qualifying)
    return a != b


def _match_by_names_for_dates(conn, match_dates: set[str], player_name: str | None,
                              opponent_name: str | None, fixtures_only: bool = False,
                              fixtures: list | None = None, source_row: dict | None = None):
    if fixtures is not None:
        rows = fixtures
    else:
        placeholders = ",".join("?" for _ in match_dates)
        rows = conn.execute(
            f"""
        SELECT m.id, m.match_date, m.round, m.tour, t.name AS tournament_name, m.player_a_id, m.player_b_id, pa.name AS player_a_name, pb.name AS player_b_name
        FROM matches m
        LEFT JOIN tournaments t ON t.id = m.tournament_id
        JOIN players pa ON pa.id = m.player_a_id
        JOIN players pb ON pb.id = m.player_b_id
        WHERE m.match_date IN ({placeholders})
        """,
            tuple(sorted(match_dates)),
        ).fetchall()
    if fixtures_only:
        return rows
    best_row = None
    best_score = 0.0
    runner_up = 0.0
    best_direction = None
    for row in rows:
        if source_row is not None:
            # Tournament names are NOT compared here: see _tournament_names_look_alike.
            if not _in_tournament_window(_csv_date(source_row.get("tourney_date")), {row["match_date"]}):
                continue
            if _rounds_conflict(source_row.get("round"), row["round"], source_row.get("draw_size")):
                continue
        score, direction = match_pair_score(player_name, opponent_name, row["player_a_name"], row["player_b_name"], preserve_ambiguous_score=True)
        if score > best_score:
            runner_up = best_score
            best_row = row
            best_score = score
            best_direction = direction
        elif score > runner_up:
            runner_up = score
    # The tournament window admits several days of fixtures at once, so a pair
    # that meets twice inside it would otherwise be resolved by "best score
    # wins" -- and the loser of that comparison gets settled against the wrong
    # match. Refuse instead.
    if best_direction is None or best_score - runner_up < 0.02:
        return None
    return best_row


def _same_disputed_match(first: dict, second: dict) -> bool:
    if first.get("tourney_id") and first.get("match_num"):
        return _same_identified_match(first, second)
    # Older conflict records did not retain IDs. Require a unique full claim
    # including tournament name; the date is the field that may be corrected.
    keys = ("tourney_name", "round", "winner_name", "loser_name", "score")
    return all(first.get(key) and second.get(key) and
               str(first[key]).strip().casefold() == str(second[key]).strip().casefold()
               for key in keys)


def _same_identified_match(first: dict, second: dict) -> bool:
    keys = ("tourney_id", "match_num", "round", "winner_name", "loser_name", "score")
    return all(first.get(key) and second.get(key) and
               str(first[key]).strip().casefold() == str(second[key]).strip().casefold()
               for key in keys)


def _row_identity(row: dict) -> tuple:
    """One source match; the same row in the ongoing and yearly files is one claim."""
    if row.get("tourney_id") and row.get("match_num"):
        keys = ("tourney_id", "match_num", "round", "winner_name", "loser_name", "score")
    else:
        keys = ("tourney_date", "tourney_name", "round", "winner_name", "loser_name", "score")
    return tuple(" ".join(str(row.get(key) or "").split()).casefold() for key in keys)


def _tournament_alias_agrees(source_row: dict, fixture) -> bool | None:
    """True/False when the repo's confirmed alias table places both names; None if it cannot."""
    from tennis_wc.sources.confirmed_metadata import confirmed_competition_meta
    keys = fixture.keys() if hasattr(fixture, "keys") else ()
    tour = fixture["tour"] if "tour" in keys else None
    tour = tour if str(tour or "").upper() in {"ATP", "WTA"} else None
    match_date = fixture["match_date"] if "match_date" in keys else None
    source = confirmed_competition_meta(source_row.get("tourney_name"), tour, match_date=match_date)
    target = confirmed_competition_meta(fixture["tournament_name"], tour, match_date=match_date)
    if source is None or target is None:
        return None
    return source == target


_GENERIC_TOURNAMENT_WORDS = {
    "atp", "wta", "itf", "challenger", "open", "masters", "championships", "championship",
    "international", "tennis", "tournament", "cup", "men", "mens", "women", "womens",
    "ladies", "singles", "qualifying", "qualifiers", "the", "de", "of",
}


def _tournament_name_tokens(value: str | None) -> set[str]:
    import re
    import unicodedata
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return {
        token for token in re.findall(r"[a-z]+", text)
        if token not in _GENERIC_TOURNAMENT_WORDS and len(token) > 1
    }


def _tournament_names_look_alike(source_row: dict, fixture) -> bool:
    """Warning-only check: alias table first, then a shared place/title word."""
    agrees = _tournament_alias_agrees(source_row, fixture)
    if agrees is not None:
        return agrees
    return bool(_tournament_name_tokens(source_row.get("tourney_name"))
                & _tournament_name_tokens(fixture["tournament_name"]))


def _date_range(start_date: str, end_date: str) -> set[str]:
    current = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    values = set()
    while current <= end:
        values.add(current.isoformat())
        current += timedelta(days=1)
    return values


def _csv_date(value: str | None) -> str | None:
    if not value:
        return None
    raw = str(value)
    if len(raw) != 8:
        return None
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"


def _int_or_none(value: str | None) -> int | None:
    if value in {None, ""}:
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


def _ensure_score_column(conn) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(match_results)").fetchall()}
    if "score_json" not in columns:
        conn.execute("ALTER TABLE match_results ADD COLUMN score_json TEXT")
