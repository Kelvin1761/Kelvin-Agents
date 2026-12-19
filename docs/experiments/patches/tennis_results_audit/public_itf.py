"""Read-only ITF source comparison. No result objects enter the production pipeline."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import NamedTuple
import re
import sys
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'tennis-wong-choi/src'))
from tennis_wc.sources.ingest_tennismylife import _sets, _score_summary
from tennis_wc.sources.name_matching import normalise_player_name

SYDNEY = ZoneInfo("Australia/Sydney")
SITE = "https://pythiatennis.com/predictions/"
TIERS = re.compile(r"(?:M15|M25|W15|W35|W50|W75|W100) [A-Za-zÀ-ž0-9 .'-]{2,90}")
TOKEN = re.compile(r"(?:6-[0-4]|[0-4]-6|7-5|5-7|(?:7-6|6-7)(?:\([0-9]{1,2}\))?)")
DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class PublicRow(NamedTuple):
    day: date
    event: str
    pair: tuple[str, str] | None
    winner: str
    sets: tuple[tuple[int, int], ...]
    valid: bool


def complete(score):
    """Require a full winner-first best-of-three in ordinary set notation."""
    if not isinstance(score, str) or not 1 <= len(score) <= 60:
        return False
    tokens = score.split()
    if len(tokens) not in (2, 3) or not all(TOKEN.fullmatch(t) for t in tokens):
        return False
    sets = _sets(score, winner_is_player_a=True)
    if len(sets) != len(tokens) or sets[-1]["player_a_games"] <= sets[-1]["player_b_games"]:
        return False
    summary = _score_summary(sets)
    return summary['player_a_sets'] == 2 and summary['player_b_sets'] == len(sets)-2


def _text(node):
    return node.get_text(" ", strip=True)


def _pair(a, b):
    names = tuple(sorted(normalise_player_name(x) for x in (a, b)))
    if names[0] == names[1] or any(len(n) > 100 or len(n.split()) < 2
                                   or any(len(s.strip('.')) < 2 for s in n.split()) for n in names):
        return None
    return names


def scoreboard(page, receipt, cutoff):
    """Only date-specific results tables. Predictions, closed matches and unclear rows are not interchangeable."""
    if not isinstance(page, bytes) or not 0 < len(page) <= 6_000_000:
        raise ValueError("size")
    if hashlib.sha256(page).hexdigest() != receipt['sha']:
        raise ValueError("changed bytes")
    stamp = datetime.fromisoformat(receipt['at'])
    day = date.fromisoformat(receipt['url'].rstrip('/').split('/')[-1])
    if (receipt['url'] != SITE + day.isoformat() + '/' or stamp.tzinfo is None
            or cutoff.tzinfo is None or stamp > cutoff or stamp.date() < day):
        raise ValueError("source or time")
    soup = BeautifulSoup(page.decode('utf-8', 'strict'), 'html.parser')
    header = f"Tennis results for {DAYS[day.weekday()]} {day.day:02d} {MONTHS[day.month-1]} {day.year}"
    if ([_text(x) for x in soup.select('h1')] != [header]
            or [x.get('href') for x in soup.select("link[rel=canonical]")] != [receipt['url']]):
        raise ValueError("not a dated result page")
    rows = []
    for table in soup.select('.card table'):
        title = table.parent.find_previous_sibling()
        if not title or len(title.select("a.match")) != 1:
            raise ValueError("missing competition")
        tournament = _text(title.select_one('a.match'))
        if not TIERS.fullmatch(tournament):
            continue
        if [_text(t) for t in table.select('th')] != ['Rd', 'Winner', 'Opponent', 'Score', '']:
            raise ValueError("wrong table")
        pair_rows = [r.select('td') for r in table.select('tr') if r.select('td')]
        expected = "1 match" if len(pair_rows) == 1 else f"{len(pair_rows)} matches"
        if not pair_rows or [_text(x) for x in title.select('span.mut')] != [expected]:
            raise ValueError("incomplete table")
        for cells in pair_rows:
            if len(cells) != 5 or any(len(cells[i].select('a')) != 1 for i in (1, 2, 4)):
                raise ValueError("unclear result row")
            stage, winner, other, score, _ = map(_text, cells)
            links = [cells[i].select_one('a').get('href', '') for i in (1, 2, 4)]
            key = _pair(winner, other)
            valid = (links[0] != links[1] and all(re.fullmatch(r'/player/[a-z0-9-]+/', u) for u in links[:2])
                     and re.fullmatch(r"/[a-z0-9-]+-vs-[a-z0-9-]+-prediction-and-stats/\?d=" + day.isoformat(), links[2])
                     and stage in {"F", "SF", "QF", "R1", "R2", "R3", "R4"} and complete(score))
            grid = _sets(score, winner_is_player_a=True) if valid else ()
            rows.append(PublicRow(day, tournament.casefold(), key, normalise_player_name(winner),
                                  tuple((q["player_a_games"], q["player_b_games"]) for q in grid), bool(valid)))
    if not rows:
        raise ValueError("no ITF result tables")
    return rows


def _comparison(target, pair, event, started, candidates, n):
    if not pair or not candidates:
        return 'name_unverified', None
    if len(candidates) != 1 or n != 1:
        return 'ambiguous', None
    row = candidates[0]
    if event.startswith('ITF '):
        if (not isinstance(row, PublicRow) or not re.fullmatch(r'ITF .+ [A-Z]{3}', event)
                or event[4:-4].casefold() != row.event):
            return 'event_unverified', None
    elif event != row.event:
        return 'event_unverified', None
    try:
        t = datetime.fromisoformat(started.replace('Z', '+00:00'))
        compatible = (t.tzinfo is not None and t.astimezone(SYDNEY).date() == target
                      and row.day == t.astimezone(timezone.utc).date())
    except (ValueError, TypeError, AttributeError, OverflowError):
        compatible = False
    if not compatible:
        return 'time_unverified', None
    if event.startswith('UTR '):
        if row.score_type != 'ordinary_sets':
            return row.score_type, None
    elif not row.valid:
        return 'score_or_link_unverified', None
    return ('possible_same_day' if row.day == target else 'possible_adjacent_day'), row


def _references(pages, target):
    refs = defaultdict(list)
    for row in pages:
        if row.pair is not None and abs((target-row.day).days) <= 1:
            refs[row.pair].append(row)
    return refs


def coverage(conn, target_date, pages, *, tour_kind='ITF'):
    """Count gaps only. Require a read-only snapshot, an exact pair, event, unique fixture and compatible date."""
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError("read-only snapshot required")
    if tour_kind not in ('ITF', 'UTR'):
        raise ValueError('unsupported tournament group')
    day = date.fromisoformat(target_date)
    refs = _references(pages, day)
    # Inspect neighbouring fixtures too, including fixtures without any tracked row.
    fixtures = conn.execute("""
        SELECT m.id,a.name,b.name,t.name,m.match_date,m.start_time_utc,m.fixture_status,
           (SELECT COUNT(*) FROM prop_tracker p WHERE p.match_id=m.id AND p.match_date=?
             AND p.result_status='PENDING') AS pending,
           EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=m.id) AS seen
        FROM matches m LEFT JOIN players a ON a.id=m.player_a_id LEFT JOIN players b ON b.id=m.player_b_id
        LEFT JOIN tournaments t ON t.id=m.tournament_id
        WHERE (m.match_date BETWEEN date(?,'-1 day') AND date(?,'+1 day'))
           OR m.id IN (SELECT x.match_id FROM prop_tracker x WHERE x.match_date=? AND x.result_status='PENDING')
        LIMIT 3001
        """, (target_date, target_date, target_date, target_date)).fetchall()
    if len(fixtures) > 3000:
        raise ValueError("fixture budget exceeded")
    frequencies = Counter(_pair(q[1], q[2]) for q in fixtures)
    counts, matches = Counter(), Counter()
    for _, a, b, tour, current, start, status, pending, seen in fixtures:
        if not pending:
            continue
        pair = _pair(a, b)
        events = refs.get(pair, [])
        if not str(tour or "").startswith(tour_kind+' '):
            label = 'outside_'+tour_kind.lower()
        elif seen:
            label = 'existing_result'
        elif current != target_date or status not in ('ACTIVE', 'NOT_LISTED'):
            label = 'fixture_changed'
        else:
            label, _ = _comparison(day, pair, tour, start, events, frequencies[pair])
        counts[label] += pending
        matches[label] += 1
    total = conn.execute("SELECT COUNT(*) FROM prop_tracker WHERE match_date=? AND result_status='PENDING'",
                         (target_date,)).fetchone()[0]
    if sum(counts.values()) != total:
        raise ValueError("incomplete denominator")
    return {"pending": total, "rows": dict(counts), "matches": dict(matches),
            "observation_only": True, "allow_settlement": False}


def _first_winner(a, b, winner, grid):
    if winner not in (a, b) or a == b or not complete(" ".join(f"{x}-{y}" for x, y in grid)):
        raise ValueError("invalid winner-oriented result")
    if grid[0][0] > grid[0][1]:
        return winner
    return a if b == winner else b


def _scope(conn, mid, day, aid, bid, old_first, alternate_first, totals):
    """Count recorded binary first-set rows only. Never write or return a proposed settlement."""
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError("read-only snapshot required")
    if aid == bid or old_first not in (aid, bid) or alternate_first not in (aid, bid):
        raise ValueError("players")
    rows = conn.execute("""
        SELECT p.subject_player_id, p.side, p.line, p.result_status, p.actual_value,
               EXISTS(SELECT 1 FROM featured_picks f WHERE f.match_id=p.match_id AND f.prop_id=p.id),
               EXISTS(SELECT 1 FROM featured_shadow_picks f WHERE f.match_id=p.match_id AND f.prop_id=p.id)
        FROM prop_tracker p WHERE p.match_id=? AND p.match_date=? AND p.prop_scope='player_first_set'
        LIMIT 101""", (mid, day.isoformat())).fetchall()
    if len(rows) > 100:
        raise ValueError("row budget")
    totals['conflict_matches'] += 1
    totals['different_first_winner'] += old_first != alternate_first
    for subject, side, line, status, actual, featured, shadow in rows:
        totals['first_set_rows'] += 1
        if (subject not in (aid, bid) or line != .5 or actual not in (0, 1) or side not in ('over', 'under')
                or status not in ('WON', 'LOST') or actual != int(subject == old_first)
                or (status == 'WON') != ((subject == old_first) == (side == 'over'))):
            totals['unverified_tracker'] += 1
        elif old_first != alternate_first:
            totals['different_if_alternate'] += 1
            totals['currently_'+status.lower()] += 1
            totals['affected_featured'] += featured
            totals['affected_shadow'] += shadow
        else:
            totals['same_first_winner'] += 1


def historical(conn, dates, pages, *, tour_kind='ITF', include_scope=False):
    """Score agreement on local records only. Neither source is treated as ground truth."""
    if tour_kind not in ("ITF", "UTR"):
        raise ValueError("unsupported tournament group")
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError("read-only snapshot required")
    if len(set(dates)) != len(dates) or not 1 <= len(dates) <= 31:
        raise ValueError("expect distinct dates in a bounded window")
    counts = Counter()
    fixtures = 0
    scope = Counter()
    for day in dates:
        refs = _references(pages, day)
        rows = conn.execute("""
          SELECT m.id, a.name, b.name, t.name, m.match_date, m.start_time_utc, m.fixture_status,
                 m.player_a_id, m.player_b_id
          FROM matches m LEFT JOIN players a ON a.id=m.player_a_id
          LEFT JOIN players b ON b.id=m.player_b_id LEFT JOIN tournaments t ON t.id=m.tournament_id
          WHERE m.match_date BETWEEN date(?,'-1 day') AND date(?,'+1 day') LIMIT 3001""",
          (day.isoformat(), day.isoformat())).fetchall()
        if len(rows) > 3000:
            raise ValueError("fixture budget exceeded")
        frequencies = Counter(_pair(q[1], q[2]) for q in rows)
        for mid, a, b, tour, current, start, status, aid, bid in rows:
            if current != day.isoformat() or not str(tour or "").startswith(tour_kind+' '):
                continue
            fixtures += 1
            previous = conn.execute("""SELECT winner_player_id,
                 CASE WHEN length(CAST(score_json AS BLOB)) <= 65536 THEN score_json END
                 FROM match_results WHERE match_id=? AND source_provider='tennisexplorer' LIMIT 5""",
                 (mid,)).fetchall()
            if not previous:
                continue
            if len(previous) != 1:
                counts["multiple_old_rows"] += len(previous)
                continue
            if status not in ('ACTIVE', 'NOT_LISTED'):
                counts["changed_fixture"] += 1
                continue
            pair = _pair(a, b)
            reason, match = _comparison(day, pair, tour, start, refs.get(pair, []), frequencies[pair])
            if not match:
                counts[reason] += 1
                continue
            winner_id, payload = previous[0]
            try:
                prior = json.loads(payload)
                if (winner_id not in (aid, bid) or aid == bid or prior.get("retired")
                        or prior.get("walkover") or prior.get("incomplete_scoreline")):
                    raise ValueError
                winner = normalise_player_name(a if winner_id == aid else b)
                grid = tuple((r["player_a_games"], r["player_b_games"]) for r in prior["sets"])
                if not grid or any(type(n) is not int or n < 0 for p in grid for n in p):
                    raise ValueError
                if winner_id == bid:
                    grid = tuple((n, m) for m, n in grid)
                a_name, b_name = normalise_player_name(a), normalise_player_name(b)
                old = _first_winner(a_name, b_name, winner, grid)
                other = _first_winner(a_name, b_name, match.winner, match.sets)
            except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
                counts["old_score_unverified"] += 1
                continue
            if include_scope and (winner != match.winner or grid != match.sets):
                ids = {a_name: aid, b_name: bid}
                _scope(conn, mid, day, aid, bid, ids[old], ids[other], scope)
            if winner != match.winner:
                counts["winner_conflict"] += 1
            elif grid != match.sets:
                counts["score_conflict"] += 1
            else:
                counts["agree"] += 1
    return {"fixtures": fixtures, "stored_rows": sum(counts.values()), "counts": dict(counts),
            **({"first_set_scope": dict(scope)} if include_scope else {}),
            "observation_only": True, "allow_settlement": False}
