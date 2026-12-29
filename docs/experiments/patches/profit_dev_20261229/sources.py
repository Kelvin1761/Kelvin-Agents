"""Local, read-only adapters for EXP-20261229-11. The date fences apply before I/O."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

PATCHES = Path(__file__).resolve().parent.parent
REPO = PATCHES.parents[2]
sys.path[:0] = [
    str(REPO / ".agents/skills/nba/nba_daily_auto"),
    str(PATCHES / "tennis_k253_rule_20261228"),
    str(PATCHES / "nba_mix_20261226"),
    str(REPO / "tennis-wong-choi/src"),
    str(REPO),
]
import nba_market_ledger as ledger
from _ro import has_table, open_ro
from wongchoi_paths import prediction_snapshot_dir, is_snapshot_staging_dir
from tennis_wc.model.market import devig
from tennis_wc.pricing import quotes
from tennis_wc.pricing.families import family_for_market
from tennis_wc.select.featured import FAMILIES
from tennis_wc.select.clean_price import _open_market
from tennis_wc.sources.ingest_odds import _pair_orientation, _sportsbet_in_play
from tennis_wc.store.evidence import read_evidence
from tennis_wc.store.odds_source_reads import OddsSourceReader, MAX_EVENT_BODY_BYTES
from tennis_wc.store.payload_archive import read_payload, PayloadArchiveError
from tennis_wc.store.results import result_agreement_clause

WINDOWS = {
    "nba": (("2026-10-21", "2026-10-28"), ("2026-11-05", "2026-11-11"), ("2026-11-25", "2026-11-30")),
    "tennis": (("2026-11-17", "2026-11-30"),),
}
stamp = ledger._aware


def allowed(sport, day):
    try:
        if date.fromisoformat(day).isoformat() != day:
            return False
    except ValueError:
        return False
    return any(lo <= day <= hi for lo, hi in WINDOWS[sport])


@dataclass(frozen=True)
class Row:
    day: str
    event: str
    market: str
    book: str
    side: str
    price: float
    other: float
    p: float
    at: datetime
    quote_at: datetime
    tip: datetime
    y: int | None
    settled: datetime | None
    close: float | None
    close_other: float | None
    close_at: datetime | None
    selected: bool
    option_id: str = ""

    @property
    def q(self):
        return devig(self.price, self.other)


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def valid_prices(a, b):
    return number(a) and number(b) and min(a, b) > 1


def contract(day, market, book):
    return "|".join((day, market, book))


def nba_day(day, records, counts):
    if not allowed("nba", day):
        raise ValueError("outside NBA dev")
    quotes_by_key, models, settlements = defaultdict(dict), defaultdict(list), defaultdict(list)
    snapshots, nominations, exclusions = defaultdict(list), defaultdict(dict), []
    for r in records:
        if r["target_date"] != day:
            raise ValueError("ledger date mismatch")
        game, kind = r.get("game_tag"), r["row_type"]
        identity = (game, r.get("player"), r.get("market"))
        if kind == "no_prediction":
            exclusions.append(r)
            continue
        if kind in ("settlement", "price_obs", "model_obs", "ou_model_obs") and not all(
            isinstance(x, str) and x for x in identity
        ):
            counts["missing_contract_identity"] += 1
            continue
        if kind == "settlement":
            settlements[identity].append(r)
            continue
        tip, written = stamp(r.get("tip_off")), stamp(r.get("recorded_at"))
        if (
            not ledger._pre_tip(r)
            or not tip
            or not written
            or written >= tip
            or tip.astimezone(ledger.SYDNEY).date().isoformat() != day
        ):
            continue
        if kind == "price_obs":
            if r.get("price_source") != "ou_two_way" or r.get("side") != "over":
                continue
            line, cap = r.get("ou_line"), stamp(r.get("captured_at"))
            if (
                r.get("capture_source") == "file_mtime"
                or not number(line)
                or line % 1 != 0.5
                or r.get("line") != line + 0.5
                or not cap
                or cap > written
            ):
                counts["invalid_quote"] += 1
                continue
            k = (*identity, line)
            # Distinct observations at one instant are ambiguous even when a later retry is good.
            quotes_by_key[k].setdefault(cap, set()).add(
                (r.get("price"), r.get("complement_price"), r.get("sportsbet_event_id"), tip, written)
            )
        elif r.get("snapshot_role") == ledger.BET_ROLE and r.get("snapshot_id"):
            made = stamp(r.get("snapshot_created_at"))
            if not made or made > written:
                continue
            # The existing selector sorts ISO strings; normalise offsets first.
            snapshots[game].append(
                {
                    "snapshot_created_at": ledger._iso(made),
                    "snapshot_role": ledger.BET_ROLE,
                    "snapshot_id": r["snapshot_id"],
                }
            )
            if kind == "selection_obs":
                ft = (r.get("diagnostics") or {}).get("featured")
                key = tuple(
                    (ft or {}).get(k)
                    for k in ("player", "market", "ou_line", "side", "price", "other_price", "p_model")
                )
                nominations[game, r["snapshot_id"]][key] = ft
            elif (
                kind in ("model_obs", "ou_model_obs") and r.get("side", "over") == "over" and number(r.get("line"))
            ):
                ou = r["line"] - 0.5 if kind == "model_obs" else r["line"]
                models[(*identity, ou)].append(r)
    excluded = ledger.no_prediction_exclusions(exclusions)
    chosen = {g: ledger._choose_view_snapshot(rows, "bet") for g, rows in snapshots.items()}
    rows = []
    for k, observations in sorted(quotes_by_key.items()):
        game, player, market, line = k
        if (day, None) in excluded or (day, game) in excluded:
            counts["no_prediction"] += 1
            continue
        label = contract(day, market, "Sportsbet")
        counts["quoted|" + label] += 1
        sid = chosen.get(game)
        matched = [r for r in models[k] if r["snapshot_id"] == sid]
        # The native OU model, when available, directly describes this contract.
        native = [r for r in matched if r["row_type"] == "ou_model_obs"]
        values = {
            (
                r.get("p_final"),
                stamp(r.get("odds_captured_at")),
                stamp(r["snapshot_created_at"]),
                stamp(r["recorded_at"]),
                stamp(r["tip_off"]),
            )
            for r in (native or matched)
        }
        if len(values) != 1:
            counts["no_unique_model"] += 1
            continue
        p, cap, made, at, tip = values.pop()
        if not number(p) or not 0 < p < 1 or cap is None or not cap <= made <= at < tip:
            counts["invalid_model"] += 1
            continue

        def pair(t, deadline):
            entries = {
                (a, b, e)
                for a, b, e, start, logged in observations.get(t, ())
                if start == tip and logged <= deadline
            }
            if len(entries) == 1:
                a, b, e = entries.pop()
                if e and valid_prices(a, b):
                    return a, b, e
            return None

        entry = pair(cap, at)
        if not entry:
            counts["no_exact_decision_pair"] += 1
            continue
        a, b, event = entry
        # Last observed exact contract. An ambiguous last tick cannot be filled with an earlier tick.
        end = max((t for t in observations if at < t < tip), default=None)
        last = pair(end, tip) if end else None
        close = last[:2] if last and last[2] == event else (None, None)
        side = "over" if p >= devig(a, b) else "under"
        selected = False
        offers = nominations[game, sid]
        for f in offers.values() if len(offers) == 1 else ():
            if not f:
                continue
            if (f.get("player"), f.get("market"), f.get("ou_line")) != (player, market, line):
                continue
            pick_side = f.get("side")
            expected = (a, b, p) if pick_side == "over" else (b, a, 1 - p)
            if (
                pick_side in ("over", "under")
                and (f.get("price"), f.get("other_price")) == expected[:2]
                and number(f.get("p_model"))
                and abs(f["p_model"] - expected[2]) <= 0.00011
            ):
                side, selected = pick_side, True
            else:
                counts["nomination_mismatch"] += 1
        if side == "under":
            a, b, p, close = b, a, 1 - p, close[::-1]
        actuals = set()
        times = []
        for s in settlements[k[:3]]:
            when = stamp(s.get("settled_at"))
            actual = s.get("actual")
            if when is None or when <= tip or s.get("outcome") not in ("hit", "miss") or not number(actual):
                actuals.add(None)
                continue
            # Settlement line is either a milestone (>= integer) or a half-point OU.
            cut = s.get("line")
            if not number(cut) or s.get("side", "over") not in ("under", "over"):
                actuals.add(None)
                continue
            won = (actual >= cut) == (s.get("side", "over") == "over")
            if int(won) != s.get("y") or won != (s["outcome"] == "hit"):
                actuals.add(None)
                continue
            actuals.add(actual)
            times.append(when)
        y = settled = None
        if len(actuals) == 1 and None not in actuals:
            y = int((actuals.pop() > line) == (side == "over"))
            settled = min(times)
        else:
            status = {s.get("outcome") for s in settlements[k[:3]]}
            why = (
                "missing_settlement"
                if not status
                else "void"
                if status == {"void"}
                else "conflicting_or_invalid_settlement"
            )
            counts[why] += 1
        rows.append(
            Row(
                day,
                game,
                market,
                "Sportsbet",
                side,
                a,
                b,
                p,
                at,
                cap,
                tip,
                y,
                settled,
                *close,
                end if close[0] else None,
                selected,
                f"{event}|{sid}|{player}|{line:g}",
            )
        )
    return rows


def nba_other_books(root):
    out = {}
    for directory in sorted(root.glob("* NBA Analysis")):
        day = directory.name[:10]
        if not allowed("nba", day):
            continue
        snaps = prediction_snapshot_dir(directory)
        files = list(directory.glob("Ladbrokes_Odds_*.json"))
        files.extend(p for p in snaps.glob("*/Ladbrokes_Odds_*.json") if not is_snapshot_staging_dir(p.parent))
        out[day] = len(files)
    return out


def nba(directory, counts, hashes=None):
    rows = []
    for path in sorted(directory.glob("*.jsonl")):
        if not allowed("nba", path.stem):
            continue
        if path.is_symlink():
            raise ValueError("unexpected ledger symlink")
        digest = hashlib.sha256()
        kinds = (
            "price_obs",
            "selection_obs",
            "model_missing",
            "model_obs",
            "ou_model_obs",
            "settlement",
            "no_prediction",
        )

        def records(stream):
            for raw in stream:
                digest.update(raw)
                line = raw.decode("utf8")
                # Reading only the relevant row types also avoids materialising large SGM payloads.
                if any('"row_type": "' + k + '"' in line for k in kinds) or '"row_type": ' not in line:
                    r = json.loads(line)
                    if r["row_type"] in kinds:
                        if r["row_type"] in ("model_obs", "ou_model_obs"):
                            r.pop("prop_training", None)
                        yield r

        with path.open("rb") as stream:
            rows.extend(nba_day(path.stem, records(stream), counts))
        if hashes is not None:
            hashes[path.stem] = digest.hexdigest()
    return rows


def same_option(r, q):
    return all(
        r.get(k) == q.get(k)
        for k in (
            "match_id",
            "source_provider",
            "bookmaker",
            "market_key",
            "market_name",
            "selection_name",
            "line",
        )
    )


def tennis_pair(batch, q, family, meta):
    # Restrict the production family parser to one receipt and one contract.
    line = q["line"]
    if family.endswith("handicap"):
        batch = [r for r in batch if number(r["line"]) and number(line) and abs(r["line"]) == abs(line)]
    else:
        batch = [r for r in batch if r["line"] == line]
    if len(batch) != 2 or len({r["selection_name"] for r in batch}) != 2:
        return None
    if not valid_prices(*(r["odds"] for r in batch)):
        return None
    if family == "player_win_a_set":
        pairs, keys = quotes.yes_no(batch), ("yes", "no")
    elif family == "first_set_winner":
        pairs, keys = quotes.first_set_winner(batch, meta), ("a", "b")
    elif family == "player_total_games":
        pairs, keys = quotes.two_way(batch), ("over", "under")
    elif family.endswith("handicap"):
        pairs, keys = quotes.spreads(batch, meta, family), ("a", "b")
    else:
        return None
    for pair in pairs.values():
        if not all(pair.get(k + "_name") for k in keys):
            continue
        for k, other in (keys, keys[::-1]):
            if pair[k + "_name"] == q["selection_name"]:
                prices = {r["selection_name"]: r["odds"] for r in batch}
                return prices[pair[k + "_name"]], prices[pair[other + "_name"]], pair[other + "_name"]
    return None


def batches(rows, q):
    groups = defaultdict(list)
    for r in rows:
        if all(
            r.get(k) == q.get(k)
            for k in ("match_id", "event_id", "source_provider", "bookmaker", "market_key", "market_name")
        ):
            groups[r["fetched_at"], r["raw_response_id"]].append(r)
    return groups


def tennis_entry(rows, quote, family, meta):
    # MIN(id) over the exact option BEFORE filtering price, time, pair, or outcome.
    first = min((r for r in rows if same_option(r, quote)), key=lambda r: r["id"], default=None)
    if not first or any(first.get(k) != quote.get(k) for k in ("id", "odds", "fetched_at", "raw_response_id")):
        return None
    batch = batches(rows, first)[first["fetched_at"], first["raw_response_id"]]
    pair = tennis_pair(batch, first, family, meta)
    if pair:
        other = next(
            r
            for r in batch
            if r["selection_name"] == pair[2]
            and (r["line"] == first["line"] or (family.endswith("handicap") and r["line"] == -first["line"]))
        )
        if other["id"] == min(r["id"] for r in rows if same_option(r, other)):
            return pair
    return None


def prop_receipt_ok(body, q, meta, batch, decision):
    if not isinstance(body, dict) or not batch:
        return False
    names = {"player_a_name": meta["a_name"], "player_b_name": meta["b_name"]}
    start = stamp(body.get("start_time_utc"))
    if (
        str(body.get("event_id")) != str(q["event_id"])
        or body.get("bookmaker") != q["bookmaker"]
        or _sportsbet_in_play(q["source_provider"], body)
        or not _open_market(body)
        or (start and decision >= start)
        or _pair_orientation(names, body) is None
    ):
        return False
    first = batch[0]
    markets = [
        m
        for m in body.get("markets") or ()
        if m.get("market_key") == first["market_key"] and m.get("market_name") == first["market_name"]
    ]
    # A receipt may contain multiple alternate lines. Each DB option must have exactly one raw price.
    for r in batch:
        options = [
            opt.get("odds")
            for m in markets
            for opt in m.get("selections") or ()
            if (opt.get("selection_name"), opt.get("line")) == (r["selection_name"], r["line"])
        ]
        if options != [r["odds"]]:
            return False
    return True


class PropReceipts(OddsSourceReader):
    """Use the shared event identity check, plus the raw prop market absent from the ML-only reader."""

    def __init__(self, conn):
        super().__init__(conn)
        self.body = lru_cache(maxsize=4)(self._body)

    def _body(self, receipt):
        if self.assess(receipt)[1]:
            return None
        row = self.conn.execute(
            "SELECT endpoint,response_json FROM raw_api_responses WHERE id=?", (receipt,)
        ).fetchone()
        if not row or row["endpoint"] not in ("/event-odds", "/event-odds-preclose"):
            return None
        try:
            return json.loads(
                read_payload(
                    self.conn, "raw_response", receipt, row["response_json"], max_bytes=MAX_EVENT_BODY_BYTES
                )
            )
        except (ValueError, TypeError, PayloadArchiveError):
            return None

    def valid(self, receipt, q, meta, batch, decision):
        return prop_receipt_ok(self.body(receipt), q, meta, batch, decision)


def fixture_ok(current, frozen):
    return current in ("ACTIVE", "NOT_LISTED") and frozen == "ACTIVE"


def quote_current(captures, q, at):
    before = [
        (stamp(c["captured_at"]), c)
        for c in captures
        if c["source_provider"] == q["source_provider"] and c["bookmaker"] == q["bookmaker"]
    ]
    if any(t is None for t, _ in before):
        return False
    prior = [(t, c) for t, c in before if t <= at]
    if not prior:
        return True
    last = max(t for t, c in prior)
    return all(
        c["listed"] and str(c["event_id"]) == str(q["event_id"]) and c["raw_response_id"] == q["raw_response_id"]
        for t, c in prior
        if t == last
    )


def tennis_close(rows, q, family, meta, opponent, at, tip, reader):
    candidates = defaultdict(set)
    for (when, receipt), batch in batches(rows, q).items():
        t = stamp(when)
        if not t or not at < t < tip or not any(same_option(r, q) for r in batch):
            continue
        match = tennis_pair(batch, q, family, meta)
        if (
            not receipt
            or not reader.valid(receipt, q, meta, batch, t)
            or any(not stamp(r["created_at"]) or not t <= stamp(r["created_at"]) < tip for r in batch)
        ):
            match = None
        candidates[t].add(match)
    if candidates:
        t = max(candidates)
        pairs = candidates[t]
        if len(pairs) == 1:
            pair = next(iter(pairs))
            if pair and pair[2] == opponent:
                return *pair[:2], t
    return None, None, None


def tennis(db, counts):
    conn = open_ro(str(db))
    try:
        conn.execute("BEGIN")  # one read transaction across prices, predictions and settlement
        exchange_inventory(conn, counts)
        return tennis_read(conn, counts, PropReceipts(conn))
    finally:
        conn.close()


def exchange_inventory(conn, counts):
    # Match-winner exchange prices have no equivalent settlement contract in the six featured prop families.
    from tennis_wc.sources.betfair_prices import fair_a

    lo, hi = WINDOWS["tennis"][0]
    for table in ("betfair_markets", "betfair_price_snapshots"):
        if not has_table(conn, table):
            counts["missing_table|" + table] += 1
            return
    end = (date.fromisoformat(hi) + timedelta(days=1)).isoformat()
    markets = conn.execute(
        """SELECT market_id,market_start_utc FROM betfair_markets
        INDEXED BY sqlite_autoindex_betfair_markets_1 WHERE market_id>'' AND market_start_utc>=?
        AND market_start_utc<?""",
        (lo, end),
    )
    for m in markets:
        tip = stamp(m["market_start_utc"])
        if not tip:
            continue
        label = contract(m["market_start_utc"][:10], "match_winner", "Betfair")
        counts["listed_exchange|" + label] += 1
        ticks = conn.execute(
            "SELECT * FROM betfair_price_snapshots WHERE market_id=? ORDER BY id", (m["market_id"],)
        ).fetchall()

        def usable(r):
            t = stamp(r["fetched_at"])
            return t and t < tip and r["status"] == "OPEN" and r["in_play"] == 0 and fair_a(dict(r)) is not None

        if not ticks or not usable(ticks[0]):
            continue
        counts["first_exchange_pair|" + label] += 1
        if ticks[0]["delayed"]:
            counts["delayed_first_exchange_pair|" + label] += 1
        start = stamp(ticks[0]["fetched_at"])
        if any(
            usable(r)
            and (
                stamp(r["fetched_at"]) > start
                or (stamp(r["last_seen_at"]) and start < stamp(r["last_seen_at"]) < tip)
            )
            for r in ticks
        ):
            counts["later_exchange_pair|" + label] += 1


def tennis_read(conn, counts, reader):
    lo, hi = WINDOWS["tennis"][0]
    fixtures = conn.execute(
        """
        SELECT m.*, a.name a_name,b.name b_name FROM matches m INDEXED BY sqlite_autoindex_matches_1
        JOIN players a ON a.id=m.player_a_id JOIN players b ON b.id=m.player_b_id
        WHERE m.source_provider>'' AND m.source_provider!='mock' AND m.match_date BETWEEN ? AND ?
        ORDER BY m.match_date,m.id""",
        (lo, hi),
    ).fetchall()
    by_pair = Counter((m["match_date"], *sorted((m["player_a_id"], m["player_b_id"]))) for m in fixtures)
    event_ids = Counter(m["market_event_id"] for m in fixtures)
    optional = {
        t: has_table(conn, t) for t in ("featured_picks", "market_captures", "preclose_market_odds_snapshots")
    }
    for t, exists in optional.items():
        if not exists:
            counts["missing_table|" + t] += 1
    picks = {}
    if optional["featured_picks"]:
        picks = {
            r["prop_id"]: dict(r)
            for r in conn.execute("SELECT * FROM featured_picks WHERE match_date BETWEEN ? AND ?", (lo, hi))
        }
        counts["published_picks_in_window"] = len(picks)
    quote_tables = ["market_odds_snapshots"]
    if optional["preclose_market_odds_snapshots"]:
        quote_tables.append("preclose_market_odds_snapshots")
    rows = []
    for m in fixtures:
        mid, day = m["id"], m["match_date"]
        if not allowed("tennis", day):
            raise ValueError("outside tennis dev")
        if (
            m["fixture_status"] not in ("ACTIVE", "NOT_LISTED")
            or not m["market_event_id"]
            or event_ids[m["market_event_id"]] != 1
            or m["player_a_id"] == m["player_b_id"]
            or by_pair[(day, *sorted((m["player_a_id"], m["player_b_id"])))] != 1
        ):
            counts["ambiguous_or_inactive_fixture"] += 1
            continue
        # prop_key is the canonical match_id|market|selection. A prefix range uses the UNIQUE index.
        props = conn.execute(
            "SELECT * FROM prop_tracker WHERE prop_key>=? AND prop_key<? AND match_id=? AND match_date=?",
            (f"{mid}|", f"{mid}}}", mid, day),
        ).fetchall()
        history = defaultdict(list)
        for table in quote_tables:
            for r in conn.execute(f"SELECT * FROM {table} WHERE match_id=?", (mid,)):
                history[table, r["market_key"]].append(dict(r))
        for (table, key), batch in history.items():
            family = family_for_market(key, batch[0]["market_name"])
            for book, n in Counter(r["bookmaker"] for r in batch).items():
                counts[f"raw_{table}|" + contract(day, family, str(book))] += n
        captures = (
            conn.execute(
                "SELECT * FROM market_captures WHERE match_id=? AND target_table='market_odds_snapshots'", (mid,)
            ).fetchall()
            if optional["market_captures"]
            else []
        )
        if not props:
            continue
        agree = conn.execute(
            f"SELECT {result_agreement_clause('m', 'id')} FROM matches m WHERE m.id=?", (mid,)
        ).fetchone()[0]
        for prop in props:
            family = family_for_market(prop["market_key"], prop["feed_market_name"])
            if family not in FAMILIES:
                continue
            counts["priced_props|" + contract(day, family, "unverified")] += 1
            proof = read_evidence(prop["pricing_evidence_json"]) or {}
            frozen = proof.get("fixture") or {}
            q = proof.get("quote") or {}
            features = proof.get("features", [])
            if (
                not isinstance(frozen, dict)
                or not isinstance(q, dict)
                or not isinstance(features, list)
                or not all(isinstance(f, dict) for f in features)
            ):
                counts["missing_or_inconsistent_prop_evidence"] += 1
                continue
            at, cap = stamp(prop["priced_at"]), stamp(q.get("fetched_at"))
            starts = (stamp(m["start_time_utc"]), stamp(frozen.get("start_time_utc")))
            if (
                not fixture_ok(m["fixture_status"], frozen.get("fixture_status"))
                or prop["is_point_in_time"] != 1
                or not all(starts)
                or not cap
                or not at
                or not cap <= at < min(starts)
                or stamp(proof.get("priced_at")) != at
                or proof.get("quote_status") != "OBSERVED"
                or any(
                    frozen.get(k) != m[k]
                    for k in ("id", "match_date", "player_a_id", "player_b_id", "market_event_id")
                )
                or prop["subject_player_id"] not in (m["player_a_id"], m["player_b_id"])
                or any(
                    not stamp(t) or stamp(t) > at
                    for t in (
                        proof.get("context_captured_at"),
                        frozen.get("updated_at"),
                        *(f.get("created_at") for f in features),
                    )
                    if t
                )
                or q.get("match_id") != mid
                or not q.get("raw_response_id")
                or not q.get("bookmaker")
                or (q.get("market_key"), q.get("market_name"), q.get("selection_name"), q.get("line"))
                != (
                    prop["feed_market_key"],
                    prop["feed_market_name"],
                    prop["feed_selection_name"],
                    prop["feed_line"],
                )
            ):
                counts["missing_or_inconsistent_prop_evidence"] += 1
                continue
            tip = min(starts)
            normal = history["market_odds_snapshots", q["market_key"]]
            entry = tennis_entry(normal, q, family, m)
            if not entry:
                counts["not_first_or_unpaired"] += 1
                continue
            a, b, other = entry
            actual = next(r for r in normal if r["id"] == q["id"])
            batch = batches(normal, actual)[actual["fetched_at"], actual["raw_response_id"]]
            if (
                (
                    q["source_provider"] == m["source_provider"]
                    and str(actual["event_id"]) != str(m["market_event_id"])
                )
                or not reader.valid(q["raw_response_id"], actual, m, batch, at)
                or not quote_current(captures, actual, at)
                or any(not stamp(r["created_at"]) or not cap <= stamp(r["created_at"]) <= at for r in batch)
            ):
                counts["invalid_receipt_or_late_entry"] += 1
                continue
            p = prop["model_prob_raw"]
            if (
                not number(p)
                or not 0 < p < 1
                or a != prop["decimal_odds"]
                or not number(prop["market_prob_fair"])
                or abs(devig(a, b) - prop["market_prob_fair"]) > 0.00011
            ):
                counts["prop_price_probability_mismatch"] += 1
                continue
            pick = picks.get(prop["id"])
            selected = False
            if pick:
                when = stamp(pick["featured_at"])
                if (
                    when
                    and at <= when < tip
                    and pick["match_id"] == mid
                    and pick["market_key"] == prop["market_key"]
                    and pick["selection"] == prop["selection"]
                    and pick["odds"] == a
                    and pick["model_prob"] == p
                    and quote_current(captures, actual, when)
                    and reader.valid(q["raw_response_id"], actual, m, batch, when)
                ):
                    selected, at = True, when
                else:
                    counts["nomination_mismatch"] += 1
            close = tennis_close(
                normal + history["preclose_market_odds_snapshots", q["market_key"]],
                actual,
                family,
                m,
                other,
                at,
                tip,
                reader,
            )
            settled = stamp(prop["settled_at"])
            y = None
            if agree and settled and tip < settled and prop["result_status"] in ("WON", "LOST"):
                y = int(prop["result_status"] == "WON")
            else:
                reason = "disputed_result" if not agree else "settlement_" + str(prop["result_status"]).lower()
                counts[reason] += 1
            rows.append(
                Row(
                    day,
                    str(mid),
                    family,
                    q["bookmaker"],
                    prop["selection"],
                    a,
                    b,
                    p,
                    at,
                    cap,
                    tip,
                    y,
                    settled if y is not None else None,
                    *close,
                    selected,
                    f"{prop['prop_key']}|{q['id']}",
                )
            )
    return rows
