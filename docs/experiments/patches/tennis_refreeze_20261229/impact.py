"""Local-only inventory and frozen-book exposure. No odds or results enter A."""

import argparse
import csv
import json
import math
import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

from build import DAY, DEV, RAW, ml_alone, official, readonly, write_json
from tennis_wc.model import elo_history
from tennis_wc.model.history import SAME_EVENT_WINDOW_DAYS, active_clause
from tennis_wc.select import featured
from tennis_wc.sources.fixture_versions import active_fixture_clause

TOL = 1e-9


def distribution(values):
    a = np.array(values, dtype=float)
    if not np.isfinite(a).all():
        raise ValueError("non-finite paired difference")
    return dict(
        n=len(a),
        changed=int((np.abs(a) > TOL).sum()),
        **(
            dict(
                min=float(a.min()),
                max=float(a.max()),
                mean=float(a.mean()),
                abs_p50=float(np.median(abs(a))),
                abs_p95=float(np.quantile(abs(a), 0.95)),
                abs_p99=float(np.quantile(abs(a), 0.99)),
            )
            if len(a)
            else {}
        ),
    )


def fixture_scorer(c, db):
    conn = official.Conn(db)
    official.patch(conn)
    conn.raw.execute("PRAGMA mmap_size=1073741824")
    F = official.F

    class SnapshotDate(date):
        @classmethod
        def today(cls):
            return DAY

    def assess(mid, stamp, historical):
        m = c.execute("SELECT * FROM matches WHERE id=?", (mid,)).fetchone()
        if not m:
            return {"reason": "fixture missing"}
        a, b, d = m["player_a_id"], m["player_b_id"], m["match_date"]
        record = dict(a=a, b=b, day=d, fixture_status=m["fixture_status"])
        if not a or not b or a == b or m["fixture_status"] == "DISPUTED":
            return dict(record, reason="fixture identity unavailable")
        record["overall"] = [
            get(c, i, d)
            for get in (elo_history.rating_as_of, elo_history.start_of_day_rating)
            for i in (a, b)
        ]
        # Reject a historical same-event collision before reading any features.
        if historical and d >= DEV.isoformat():
            return dict(record, reason="same-event window crosses dev end")
        if (
            historical
            and c.execute(
                f"""SELECT 1 FROM player_match_history WHERE player_id=? AND opponent_id=?
            AND match_date BETWEEN date(?,?) AND date(?,'+1 day') AND {active_clause()} LIMIT 1""",
                (a, b, d, f"-{SAME_EVENT_WINDOW_DAYS} days", d),
            ).fetchone()
        ):
            return dict(record, reason="same-event window")
        if historical:
            priced, start = featured._utc(stamp), featured._utc(m["start_time_utc"])
            if not priced or not start or priced >= start:
                return dict(record, reason="missing pre-start cutoff")
        try:
            with patch.object(F, "_market", return_value={}), patch.object(F, "date", SnapshotDate):
                snapshot, _ = F.assemble_match_feature_snapshot(mid, persist_derived=False, as_of=stamp)
        except ValueError as exc:
            return dict(record, reason=str(exc))
        scored = ml_alone.apply(snapshot["ml_alone_inputs"])
        if not scored["used"]:
            return dict(record, reason=scored["reason"])
        return dict(record, probability=scored["probability"])

    return conn, assess


def rating_inventory(c, day):
    latest = {}
    for key, table in [("v1", "player_elo_history"), ("v2", "player_elo_history_v2")]:
        latest[key] = [
            list(r)
            for r in c.execute(
                # The PK guarantees a unique max date per player/surface. SQLite selects
                # its rowid alongside MAX. Read those rows in physical order on the HDD.
                f"""SELECT player_id,surface,rating,as_of_date FROM {table}
                    WHERE rowid IN (SELECT rid FROM (
                        SELECT rowid AS rid,MAX(as_of_date) FROM {table}
                        WHERE as_of_date<=? GROUP BY player_id,surface))""",
                (day.isoformat(),),
            )
        ]
        print(key, len(latest[key]), "player/surface ratings", flush=True)
    activity = dict(
        c.execute(
            f"""SELECT player_id,MAX(match_date) FROM player_match_history
        WHERE id IN (SELECT id FROM player_match_history WHERE match_date BETWEEN '2026-10-01' AND ?)
        AND {active_clause()} GROUP BY player_id""",
            (day.isoformat(),),
        )
    )
    return latest, activity


def inventory(db, output, day=DAY):
    c = sqlite3.connect(readonly(db), uri=True)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    c.execute("PRAGMA temp_store=MEMORY")
    c.execute("PRAGMA mmap_size=1073741824")
    # Start from the much smaller operational tables; no new outcome queries in the reserved window.
    picks = featured.picks_with_results(c, until=DEV.isoformat(), read_only=True)
    archived = [
        dict(r)
        for r in c.execute(
            "SELECT id,match_id,match_date FROM featured_picks WHERE match_date>? AND match_date<=?",
            (DEV.isoformat(), day.isoformat()),
        )
    ]
    latest, activity = rating_inventory(c, day)
    print("rating/fixture inventory complete", flush=True)
    model, why = ml_alone.load()
    if model is None:
        raise ValueError(why)
    # Replay only the dev subset. The sealed book is audited separately.
    conn, assess = fixture_scorer(c, db)
    facts = {}
    for i, r in enumerate(picks, 1):
        facts[r["match_id"]] = assess(r["match_id"], r["featured_at"], True)
        if i % 25 == 0:
            print("checked", i, "sealed picks", flush=True)
    write_json(
        output,
        dict(
            latest=latest,
            activity=activity,
            picks=[
                {
                    k: r[k]
                    for k in (
                        "id",
                        "prop_id",
                        "match_id",
                        "match_date",
                        "unit_profit",
                        "result_status",
                        "selection",
                        "odds",
                    )
                }
                for r in picks
            ],
            post_dev_picks=archived,
            facts=facts,
            model_sha256=model["sha256"],
        ),
    )
    c.close()
    conn.raw.close()


def upcoming(db, as_of, output):
    from contextlib import closing

    moment = featured._utc(as_of)
    if moment is None:
        raise ValueError("seven-day horizon needs an aware timestamp")
    end = moment + timedelta(days=7)
    with closing(sqlite3.connect(readonly(db), uri=True)) as c:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA query_only=ON")
        conn, assess = fixture_scorer(c, db)
        rows = []
        missing_start = []
        for r in c.execute(
            f"""SELECT m.*, a.name AS player_a, b.name AS player_b FROM matches m
                 LEFT JOIN players a ON a.id=m.player_a_id LEFT JOIN players b ON b.id=m.player_b_id
                 WHERE m.match_date BETWEEN ? AND ? AND {active_fixture_clause(c)}""",
            ((moment.date() - timedelta(days=1)).isoformat(), (end.date() + timedelta(days=1)).isoformat()),
        ):
            start = featured._utc(r["start_time_utc"])
            if start is None:
                if moment.date().isoformat() <= r["match_date"] <= end.date().isoformat():
                    missing_start.append(r["id"])
                continue
            if not moment <= start < end:
                continue
            fact = assess(r["id"], as_of, False)
            rows.append(
                dict(
                    match_id=r["id"],
                    event=r["provider_match_id"],
                    start=r["start_time_utc"],
                    player_a=r["player_a"],
                    player_b=r["player_b"],
                    **fact,
                )
            )
        conn.raw.close()
    write_json(
        output, dict(as_of=as_of, end_exclusive=end.isoformat(), matches=rows, missing_start=missing_start)
    )


def changed_elo(x, y):
    sides = (x.get("a"), x.get("b")), (y.get("a"), y.get("b"))
    prior, repaired = x.get("overall"), y.get("overall")
    if repaired and sides[0] == sides[1][::-1]:
        repaired = [repaired[1], repaired[0], repaired[3], repaired[2]]
    return (
        prior != repaired
        if prior is None or repaired is None
        else any(
            abs(v - w) > TOL if v is not None and w is not None else v != w for v, w in zip(prior, repaired)
        )
    )


def future_pairs(left, right, receipt=None):
    def events(report):
        rows = {r["event"]: r for r in report["matches"]}
        if len(rows) != len(report["matches"]):
            raise ValueError("ambiguous upcoming event")
        return rows

    if left["as_of"] != right["as_of"] or left["end_exclusive"] != right["end_exclusive"]:
        raise ValueError("different seven-day windows")
    a, b = events(left), events(right)
    deltas = []
    identity_changed = []
    elo_changed = []
    exposed = []
    people, fixtures = repair_ids(receipt) if receipt else (set(), set())
    for event in sorted(a.keys() & b.keys()):
        x, y = a[event], b[event]
        if changed_elo(x, y):
            elo_changed.append(event)
        if any(r["match_id"] in fixtures or people.intersection((r.get("a"), r.get("b"))) for r in (x, y)):
            exposed.append(event)
        p, q = x.get("probability"), y.get("probability")
        if {x.get("a"), x.get("b")} != {y.get("a"), y.get("b")}:
            identity_changed.append(event)
        elif p is not None and q is not None:
            deltas.append((q if x["a"] == y["a"] else 1 - q) - p)
    return dict(
        before=left,
        after=right,
        after_only=sorted(b.keys() - a.keys()),
        before_only=sorted(a.keys() - b.keys()),
        identity_changed=identity_changed,
        elo_changed=elo_changed,
        receipt_exposed=exposed,
        paired_A=distribution(deltas),
    )


def elo_report(left, right):
    # v2 records both participants after a result, even for one-sided source history.
    last_played = {}
    for snapshot in (left, right):
        for player, day in snapshot["activity"].items():
            last_played[int(player)] = max(last_played.get(int(player), ""), day)
        for player, surface, _, day in snapshot["latest"]["v2"]:
            if not surface:
                last_played[player] = max(last_played.get(player, ""), day)
    stats = {}
    for ver in ("v1", "v2"):

        def rates(src):
            return {(i, s): v for i, s, v, _ in src["latest"][ver]}

        a, b = rates(left), rates(right)
        group = {}
        all_keys = a.keys() | b.keys()
        october = {k for k in all_keys if last_played.get(k[0], "") >= "2026-10-01"}
        november = {k for k in october if last_played[k[0]] >= "2026-11-01"}
        for label, cohort in (
            ("all", all_keys),
            ("2026-10-01", october),
            ("inactive_since_october", all_keys - october),
            ("2026-11-01", november),
        ):
            for surface in sorted({s for _, s in all_keys}):
                keys = {k for k in cohort if k[1] == surface}
                both = keys & a.keys() & b.keys()
                delta = [b[k] - a[k] for k in both]
                group[label, surface or "overall"] = dict(
                    distribution(delta),
                    before_only=len(keys - b.keys()),
                    after_only=len(keys - a.keys()),
                    abs_ge_25=sum(abs(v) >= 25 for v in delta),
                    abs_ge_100=sum(abs(v) >= 100 for v in delta),
                )
        stats[ver] = {start: {s: v for (g, s), v in group.items() if g == start} for start, _ in group}
    return stats


def repair_ids(receipt):
    changed_players = {r["player_id"] for k in ("tours", "rankings", "replays") for r in receipt[k]}
    changed_players.update(v for r in receipt["splits"] for v in (r["parent"], r["child"]))
    for entry in receipt.get("history", []):
        if entry.get("to") and entry["old"] != entry["to"]:
            changed_players.update((entry["old"], entry["to"]))
    changed_fixtures = {r["match_id"] for k in ("fixtures", "fixture_held") for r in receipt[k]}
    return changed_players, changed_fixtures


def exposure(subset):
    vals = [r["unit_profit"] for r in subset if r["unit_profit"] is not None]
    return dict(
        picks=len(subset),
        unresolved=len(subset) - len(vals),
        booked_u=round(sum(vals), 6),
        hypothetical_skip_delta_u=round(-sum(vals), 6),
    )


def sealed_book(db, receipt):
    """Operational accounting only. Identify receipt exposure before joining settled paper stakes."""
    from contextlib import closing

    people, fixtures = repair_ids(receipt)
    with closing(sqlite3.connect(readonly(db), uri=True)) as c:
        c.row_factory = sqlite3.Row
        held = {
            r["id"]
            for r in c.execute(
                """SELECT f.id,f.match_id,m.player_a_id,m.player_b_id
            FROM featured_picks f LEFT JOIN matches m ON m.id=f.match_id WHERE f.match_date<=?""",
                (DAY.isoformat(),),
            )
            if r["match_id"] in fixtures or people.intersection((r["player_a_id"], r["player_b_id"]))
        }
        # No match_results, model predictions or hypothetical replacements enter this accounting join.
        rows = featured.picks_with_results(c, until=DAY.isoformat(), read_only=True)
    return [
        dict(
            id=r["id"],
            match_id=r["match_id"],
            prop_id=r["prop_id"],
            match_date=r["match_date"],
            odds=r["odds"],
            selection=r["selection"],
            status=r["result_status"],
            unit_profit=r["unit_profit"],
            receipt_exposed=r["id"] in held,
        )
        for r in rows
    ]


def book_totals(before, after):
    if [{k: v for k, v in r.items() if k != "receipt_exposed"} for r in before] != [
        {k: v for k, v in r.items() if k != "receipt_exposed"} for r in after
    ]:
        raise ValueError("sealed pick or accounting entry changed")
    selected = [r for r, new in zip(before, after) if r["receipt_exposed"] or new["receipt_exposed"]]
    return dict(
        picks=len(before),
        booked_u=exposure(before)["booked_u"],
        actual_ledger_delta_u=0.0,
        receipt_exposed=exposure(selected),
        exposed_rows=selected,
    )


def compare_book(left, right, receipt):
    def by_id(rows):
        result = {r["id"]: r for r in rows}
        if len(result) != len(rows):
            raise ValueError("duplicate book identity")
        return result

    a, b = by_id(left["picks"]), by_id(right["picks"])
    if a != b or by_id(left["post_dev_picks"]) != by_id(right["post_dev_picks"]):
        raise ValueError("frozen book differs across snapshots")
    changed_players, changed_fixtures = repair_ids(receipt)
    rows = []
    for r in a.values():
        mid = str(r["match_id"])
        x, y = left["facts"][mid], right["facts"][mid]
        if r["match_date"] >= DEV.isoformat():
            x, y = ({**v, "probability": None, "reason": "same-event window crosses dev end"} for v in (x, y))
        sides = (x.get("a"), x.get("b")), (y.get("a"), y.get("b"))
        direct = (
            r["match_id"] in changed_fixtures
            or sides[0] != sides[1]
            or bool(changed_players.intersection(sides[0] + sides[1]))
        )
        old, new = x.get("probability"), y.get("probability")
        if sides[0] == sides[1][::-1] and new is not None:
            new = 1 - new
        paired = old is not None and new is not None and set(sides[0]) == set(sides[1])
        delta = new - old if paired else None
        elo = changed_elo(x, y)
        rows.append(
            dict(
                **r,
                direct=direct,
                elo_changed=elo,
                delta_A=delta,
                before_reason=x.get("reason"),
                after_reason=y.get("reason"),
                availability_changed=(old is None) != (new is None),
            )
        )
    return dict(
        all=exposure(rows),
        direct=exposure([r for r in rows if r["direct"]]),
        asof_elo=exposure([r for r in rows if r["elo_changed"]]),
        a_changed=exposure([r for r in rows if abs(r["delta_A"] or 0) > TOL]),
        a_probability=distribution([r["delta_A"] for r in rows if r["delta_A"] is not None]),
        after_missing=dict(Counter(r["after_reason"] for r in rows if r["after_reason"])),
        after_dev_archived_count=len(left["post_dev_picks"]),
        rows=rows,
    )


def compare_tables(before, after, out, *, frozen_inputs=()):
    from vs_production import csv_rows, read_rows

    a, b = (read_rows([p]) for p in (before, after))
    model, why = ml_alone.load()
    if not model:
        raise ValueError(why)
    counts, differences, deltas = Counter(before_only=0, after_only=0), Counter(), []

    def key(row):
        return tuple(None if math.isnan(v) else v for v in ml_alone.features(row, model))

    with (out / "row_diff.csv").open("w", newline="") as stream:
        w = csv.writer(stream)
        w.writerow(["match_id", "status", "changed_columns", "before_A", "after_A", "delta_A"])
        for mid in sorted(a.keys() | b.keys()):
            if mid not in a or mid not in b:
                status = "after_only" if mid in b else "before_only"
                counts[status] += 1
                w.writerow([mid, status, "", "", "", ""])
                continue
            x, y = a[mid], b[mid]
            old, new = key(x), key(y)
            cols = [c for c, v, z in zip(model["columns"], old, new) if v != z]
            differences.update(cols)
            counts["paired"] += 1
            counts["changed_inputs"] += bool(cols)
            counts["changed_label"] += x["y"] != y["y"]
            counts["changed_date"] += x["date"] != y["date"]
            sides = (
                tuple(x[c] for c in ("subject_id", "other_id")),
                tuple(y[c] for c in ("subject_id", "other_id")),
            )
            raw_changed = any(x[c] != y[c] for c in RAW)
            counts["changed_raw_features"] += raw_changed
            counts["unmatched_people"] += set(sides[0]) != set(sides[1])
            counts["swapped_sides"] += sides[0] == sides[1][::-1]
            p = q = delta = None
            if (
                set(sides[0]) == set(sides[1])
                and x["date"] == y["date"]
                and all(
                    r["has_v2"] == "1"
                    and r["surface"]
                    and r["tier"] in model["tiers"]
                    and r["tour"] in model["tours"]
                    for r in (x, y)
                )
            ):
                # Identical features give an exactly zero paired gap.
                if cols or sides[0] != sides[1]:
                    p, q = [
                        1 / (1 + math.exp(-ml_alone.score(ml_alone.features(r, model), model)))
                        for r in (x, y)
                    ]
                    if sides[0] != sides[1]:
                        q = 1 - q
                    delta = q - p
                else:
                    delta = 0.0
                deltas.append(delta)
            if (
                cols
                or raw_changed
                or any(x[c] != y[c] for c in ["date", "y", "has_v2", "subject_id", "other_id"])
            ):
                w.writerow([mid, "paired", " ".join(cols), p, q, delta])
    original = Counter()
    for r in csv_rows(frozen_inputs):
        mid = int(r["match_id"])
        original["rows"] += 1
        if mid not in a or mid not in b:
            original["not_in_both_rebuilds"] += 1
            continue
        x, y = a[mid], b[mid]
        before_key = key(x)
        changed = before_key != key(y)
        original["paired"] += 1
        original["changed_inputs"] += changed
        if changed and r["date"] == x["date"] == y["date"] and r["y"] == x["y"] == y["y"]:
            original["old_inputs_match_before_repair"] += key(r) == before_key
    return dict(
        before=len(a),
        after=len(b),
        **counts,
        changed_fraction=counts["changed_inputs"] / counts["paired"] if counts["paired"] else None,
        columns=differences,
        model_sha256=model["sha256"],
        paired_A=distribution(deltas),
        original_freeze=dict(original) if frozen_inputs else None,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("inventory")
    inv.add_argument("db", type=Path)
    inv.add_argument("output", type=Path)
    book = sub.add_parser("book")
    book.add_argument("before", type=Path)
    book.add_argument("after", type=Path)
    book.add_argument("receipt", type=Path)
    book.add_argument("output", type=Path)
    future = sub.add_parser("upcoming")
    future.add_argument("db", type=Path)
    future.add_argument("receipt", type=Path)
    future.add_argument("output", type=Path)
    comp = sub.add_parser("report")
    comp.add_argument("folder", type=Path)
    comp.add_argument("receipt", type=Path)
    comp.add_argument(
        "--original-table", type=Path, help="verify membership against the sealed incumbent inputs"
    )
    args = p.parse_args()
    if args.cmd == "inventory":
        inventory(args.db, args.output)
    elif args.cmd == "book":
        receipt = json.loads(args.receipt.read_bytes())
        write_json(
            args.output, book_totals(sealed_book(args.before, receipt), sealed_book(args.after, receipt))
        )
    elif args.cmd == "upcoming":
        upcoming(args.db, json.loads(args.receipt.read_bytes())["as_of_utc"], args.output)
    else:
        out = args.folder
        left, right = [json.loads((out / f"{s}-inventory.json").read_bytes()) for s in ("before", "after")]
        if (
            left["model_sha256"] != right["model_sha256"]
            or left["model_sha256"] != ml_alone.manifest()["sha256"]
        ):
            raise ValueError("different incumbent models in fixture audit")
        receipt = json.loads(args.receipt.read_bytes())
        from vs_production import verified_inputs

        original = verified_inputs(args.original_table)[0] if args.original_table else ()
        report = dict(
            book=json.loads((out / "sealed-book.json").read_bytes()),
            elo=elo_report(left, right),
            featured=compare_book(left, right, receipt),
            future=future_pairs(
                *(json.loads((out / f"{s}-upcoming.json").read_bytes()) for s in ("before", "after")),
                receipt=receipt,
            ),
            tables=compare_tables(
                out / "before/table.csv", out / "after/table.csv", out, frozen_inputs=original
            ),
        )
        write_json(out / "impact.json", report)
