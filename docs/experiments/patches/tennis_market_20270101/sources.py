"""EXP-20270101-03. Local sealed logits, read-only identity metadata and neutral book sides."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
PATCHES = HERE.parent
ROOT = PATCHES.parents[2]
for sibling in ("tennis_event_reuse_20261230", "tennis_rebuild2/stage1", "tennis_k253_rule_20261228"):
    sys.path.insert(0, str(PATCHES / sibling))
from incumbent import MODEL, REFREEZE, SCRATCH, gate, sha
from run import name_key, score_raw
from _ro import open_ro
from tennis_wc.sources.ingest_tennismylife import _GENERIC_TOURNAMENT_WORDS, _rounds_conflict
from tennis_wc.model.features.round_labels import normalise_round
from tennis_wc.sources.name_matching import normalise_player_name

BOOKS = ("PS", "Avg", "B365", "Max")
YEARS = {"dev": range(2021, 2024), "holdout": range(2024, 2026)}
BOOK_ROOT = SCRATCH / "tennis-unified-20261028"


def in_window(day, window):
    return day.year in YEARS[window]


def book_path(root, tour, year):
    for path in [root / "books-2020-2025" / f"tennisdata_{tour.lower()}_{year}.xlsx",
                 root / "f03-f09" / f"price-mirror-{tour.lower()}" / f"{tour}-{year}.xlsx",
                 root / "f03-f09/price-official-prefix" / f"{tour}-{year}.xlsx"]:
        if path.is_file():
            return path
    raise FileNotFoundError(f"missing local workbook {tour} {year}")


def event_key(label):
    # Keep edition numbers and word order. Never use a generic word alone.
    tokens = normalise_player_name(label).split()
    return tuple(t for t in tokens if t not in _GENERIC_TOURNAMENT_WORDS)


@dataclass(frozen=True)
class Identity:
    tour: str
    day: date
    surface: str
    names: tuple
    events: tuple
    stage: str
    draw: int = 0


@dataclass
class BookRow:
    identity: Identity
    completed: bool
    available: frozenset
    prices: dict | None
    winner: tuple | None
    scoreline: tuple | None


def price_pair(raw, prefix, suffixes):
    try:
        pair = tuple(float(raw[prefix+s]) for s in suffixes)
    except (TypeError, ValueError, KeyError):
        return None
    return pair if all(math.isfinite(x) and x > 1 for x in pair) else None


def book_stage(value):
    text = str(value or "").lower().strip()
    ord_round = re.fullmatch(r"([1-7])(?:st|nd|rd|th) round",text)
    if ord_round:
        return "R"+ord_round[1]
    if text == "round robin":
        return "RR"
    return normalise_round(text.removeprefix("the "))


def resolve_draws(books):
    stages = defaultdict(set)
    for b in books:
        stages[b.identity.events].add(b.identity.stage)
    for b in books:
        seen = stages[b.identity.events]
        rounds = {int(k[1:]) for k in seen if re.fullmatch(r"R[1-7]",k)}
        if "QF" in seen and rounds and rounds == set(range(1,max(rounds)+1)):
            b.identity = replace(b.identity,draw=8 * 2**max(rounds))


def rounds_agree(model,book):
    if model.stage not in {"F","SF","QF","R16","R32","R64","R128","RR"}:
        return False
    if book.stage == "UNKNOWN" or (re.fullmatch(r"R[1-7]",book.stage) and not 2 <= book.draw <= 128):
        return False
    return not _rounds_conflict(model.stage,book.stage,book.draw)


def book_row(raw, tour, *, score):
    sides = sorted((name_key(str(raw[k] or ""), True), suffix)
                   for k, suffix in (("Winner", "W"), ("Loser", "L")))
    names, suffixes = zip(*sides)
    day = raw["Date"]
    if isinstance(day, datetime):
        day = day.date()
    ident = Identity(tour, day, str(raw["Surface"] or "").lower(), names,
                     (raw["Tournament"], raw["Location"]),book_stage(raw["Round"]))
    quotes = {key: price_pair(raw, key, suffixes) for key in BOOKS}
    completed = str(raw["Comment"]).strip().casefold() == "completed"
    line = None
    if score and completed:
        try:
            line = tuple((int(raw[f"W{i}"]), int(raw[f"L{i}"])) for i in range(1,6)
                         if raw.get(f"W{i}") is not None or raw.get(f"L{i}") is not None)
        except (KeyError, TypeError, ValueError):
            pass
    return BookRow(ident, completed, frozenset(k for k,p in quotes.items() if p),
                   quotes if score else None, names[suffixes.index("W")] if score else None, line)


def block(identity):
    if (not identity.surface or not all(all(key) for key in identity.names)
            or len(set(identity.names)) != 2):
        return None
    return identity.tour, identity.surface, tuple(sorted(identity.names))


def link(models, books):
    """Construct the full candidate graph before testing degrees on either side."""
    index = defaultdict(list)
    for j, b in enumerate(books):
        key = block(b)
        if key is not None:
            events = {event_key(e) for e in b.events} - {()}
            index[key].append((j, b, events))
    edges = {}
    degree = Counter()
    for mid, model in models.items():
        events = {event_key(e) for e in model.events} - {()}
        hits = [j for j, b, titles in index.get(block(model), ())
                if -1 <= (b.day-model.day).days <= 16 and events & titles and rounds_agree(model,b)]
        degree.update(hits)
        if len(hits) == 1:
            edges[mid] = hits[0]
    return {mid: j for mid,j in edges.items() if degree[j] == 1}


def aligned_prices(book, model):
    direct = model.names[0] == book.identity.names[0]
    return {k: p if direct or p is None else p[::-1] for k,p in book.prices.items()}


def check_settlement(book, model, y):
    observed = int(book.winner == model.names[0])
    if y not in (0,1) or y != observed:
        raise ValueError("settlement disagrees with locked model side")
    return observed


def primary(prices):
    for k in ("PS", "Avg"):
        if prices[k] is not None:
            return k, prices[k]
    return None, None


def sealed(window, score):
    walk = MODEL / "walk_forward_pred.csv"
    mask = REFREEZE / "before/table.csv"
    inputs, hashes = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    audit = json.loads((PATCHES / "tennis_event_reuse_20261230/incumbent.json").read_text())
    if (hashes != audit["table_sha256"] or sha(walk) != audit["prediction_sha256"] or
            sha(mask) != audit["pre_repair_table_sha256"]):
        raise ValueError("sealed inputs changed")
    records = {}
    for r in gate.csv_rows([walk]):
        day = date.fromisoformat(r["date"])
        if not in_window(day, window):
            continue
        mid = int(r["match_id"])
        if mid in records:
            raise ValueError("duplicate A")
        records[mid] = {"day": day}
        if score:
            records[mid].update(y=int(float(r["y"])), a=float(r["z_walk_forward"]))
    for kind, files in (("features", inputs), ("mask", [mask])):
        seen = set()
        for r in gate.csv_rows(files):
            mid = int(r["match_id"])
            if mid not in records:
                continue
            m = records[mid]
            if mid in seen or r["date"] != m["day"].isoformat():
                raise ValueError(f"conflicting {kind} identity {mid}")
            seen.add(mid)
            if score and float(r["y"]) != m["y"]:
                raise ValueError(f"conflicting sealed label {mid}")
            if kind == "features":
                m.update(tour=r["tour"], surface=r["surface"], tier=r["tier"])
                if score:
                    m["p"] = float(r["z_rating_model"])
            else:
                if r["has_v2"] not in ("0","1"):
                    raise ValueError("invalid availability flag")
                m.update(v2=r["has_v2"] == "1", sides=(int(r["subject_id"]),int(r["other_id"])))
        if seen != records.keys():
            raise ValueError(f"missing {kind} records")
    return records


def identities(conn, models, score):
    idents = {}
    for mid in sorted(models):
        m = models[mid]
        r = conn.execute("""
            SELECT h.match_date,h.player_id,h.opponent_id,h.tour,h.surface,t.name AS event,
                   pa.name AS first,pb.name AS second,h.provider_match_id,h.raw_response_id,
                   h.tournament_external_id,h.round
            FROM player_match_history h
            JOIN players pa ON h.player_id=pa.id JOIN players pb ON h.opponent_id=pb.id
            LEFT JOIN tournaments t ON (t.source_provider,t.external_id)=(h.source_provider,h.tournament_external_id)
            WHERE h.id=?""", (mid,)).fetchone()
        if r is None or (r["match_date"],r["tour"],r["surface"]) != (m["day"].isoformat(),m["tour"],m["surface"]):
            continue
        a,b = gate.match_sides(mid,r["player_id"],r["opponent_id"])
        if (a,b) != m["sides"]:
            continue
        names = (r["first"],r["second"]) if a == r["player_id"] else (r["second"],r["first"])
        keys = tuple(name_key(n) if n and len(n.split()) >= 2 else ("","") for n in names)
        idents[mid] = Identity(m["tour"],m["day"],m["surface"],keys,(r["event"],),r["round"])
        if score:
            m["audit_ref"] = (r["raw_response_id"],r["tournament_external_id"],r["provider_match_id"])
    return idents


def audit_sample(conn, locked):
    """Independently compare the complete set score via original source ID, after linkage."""
    import random
    sample = random.Random(20270101).sample(sorted(locked),min(100,len(locked)))
    batches = defaultdict(list)
    for mid in sample:
        (raw,event,ref), line = locked[mid]
        match_num = re.search(r"-(\d+)-(?:winner|loser)$",ref)
        if match_num:
            batches[raw].append((event,match_num[1],line))
    counts = dict(sample=len(sample), confirmed=0, wrong=0, unverified=len(sample))
    for raw, refs in batches.items():
        # Only annual development source payloads. No validation labels in the audit.
        row = conn.execute("""SELECT response_json FROM raw_api_responses WHERE id=? AND
                (endpoint LIKE '%2021.csv' OR endpoint LIKE '%2022.csv' OR endpoint LIKE '%2023.csv')""",(raw,)).fetchone()
        if not row:
            continue
        lookup = defaultdict(list)
        for r in json.loads(row[0]):
            lookup[r.get("tourney_id"),str(r.get("match_num"))].append(r.get("score"))
        for event,num,line in refs:
            vals = lookup[event,num]
            if len(vals) == 1 and line and score_raw(vals[0] or ""):
                counts["confirmed" if score_raw(vals[0]) == line else "wrong"] += 1
                counts["unverified"] -= 1
    return counts


def collect(window, *, score, orchestrator=False):
    if score and window == "holdout" and not orchestrator:
        raise PermissionError("holdout settlement requires the orchestrator")
    models = sealed(window, score)
    books, fingerprints = [], {}
    for year in YEARS[window]:
        for tour in ("ATP","WTA"):
            path = book_path(BOOK_ROOT,tour,year)
            fingerprints[str(path.relative_to(BOOK_ROOT))] = sha(path)
            wb = load_workbook(path,read_only=True,data_only=True)
            try:
                season = []
                rows = wb.active.values
                headers = next(rows)
                for values in rows:
                    raw = dict(zip(headers, values))
                    if isinstance(raw["Date"],date) and in_window(raw["Date"],window):
                        season.append(book_row(raw,tour,score=score))
                resolve_draws(season)
                books.extend(season)
            finally:
                wb.close()
    counts = defaultdict(Counter)
    for b in books:
        counts[f"{b.identity.day.year} {b.identity.tour}"]["book_rows"] += 1
    rows, audit_rows = [], {}
    linkage = hashlib.sha256()
    with closing(open_ro(str(SCRATCH / "tennis-ident-20261229/copy.db"))) as conn:
        conn.execute("PRAGMA cache_size=-8192")
        conn.execute("BEGIN")
        identities_by_id = identities(conn, models, score)
        pairs = link(identities_by_id,[b.identity for b in books])
        for mid,m in models.items():
            cell = counts[f"{m['day'].year} {m['tour']}"]
            cell["A"] += 1
            cell["A_P"] += int(m["v2"])
            if mid not in identities_by_id:
                cell["identity_conflict"] += 1
            if mid not in pairs:
                continue
            cell["linked"] += 1
            b = books[pairs[mid]]
            # Stable IDs and model-facing identity, blind to winner, odds amounts and labels.
            linkage.update(repr((mid,pairs[mid],identities_by_id[mid],b.identity,m["v2"],b.completed,
                                 tuple(sorted(b.available)))).encode())
            if not b.completed:
                cell["noncompleted"] += 1
                continue
            if not m["v2"]:
                continue
            cell["completed_AP"] += 1
            source = next((k for k in ("PS","Avg") if k in b.available),None)
            if source:
                cell[source] += 1
                cell["primary"] += 1
            if "B365" in b.available:
                cell["B365"] += 1
            if not score:
                continue
            ident = identities_by_id[mid]
            try:
                y = check_settlement(b,ident,m["y"])
            except ValueError as exc:
                raise ValueError(f"paired result conflict {mid}") from exc
            if not all(math.isfinite(m[k]) for k in ("a","p")):
                raise ValueError(f"nonfinite sealed logit {mid}")
            audit_rows[mid] = (m["audit_ref"], b.scoreline)
            rows.append(dict(mid=mid, day=b.identity.day.isoformat(), tour=m["tour"], surface=m["surface"],
                             tier=m["tier"], a=m["a"], p=m["p"], y=y, quotes=aligned_prices(b,ident)))
        audit = audit_sample(conn,audit_rows) if score and window == "dev" else None
    fingerprints["paired_identity_sha256"] = linkage.hexdigest()
    return rows,dict(counts),fingerprints,audit
