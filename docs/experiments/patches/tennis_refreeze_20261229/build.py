"""Build each snapshot in a separate process (the historical replay binds its DB process-wide)."""

import argparse
import csv
import hashlib
import json
import sqlite3
import random
import sys
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [
    str(HERE.parent / "tennis_mlalone_20261227"),
    str(HERE.parent / "dimension_pair_20261224"),
    str(ROOT / ".agents/scripts"),
    str(HERE.parent / "tennis_elo_dedupe_20261224"),
]
import tennis_official as official
from vs_production import match_sides, write_json
from tennis_wc.model import ml_alone
from tennis_wc.model.features import ml_inputs
from tennis_wc.store.ranking_reads import RankingReader, DATE_SQL
from colab_followup import digest
from colab_queue import domain_dev_end
from run import cutoffs

DAY = date(2026, 12, 29)
DEV = min(date(2026, 11, 30), domain_dev_end("tennis"))
MAN = ml_alone.manifest()
RAW = [c for c in MAN["columns"] if c.startswith("z_")]
META = ["match_id", "date", "tour", "surface", "tier", "y"]
FIELDS = META + RAW


def require_historical_availability():
    raise ValueError("historical availability of results, identities and features is unverified")


def judge_dependencies():
    original = HERE.parent / "tennis_mlalone_20261227"
    files = (
        HERE / "build.py",
        HERE / "judge.py",
        original / "freeze.py",
        original / "vs_production.py",
        original / "judge.py",
        HERE.parent / "dim_confirm_20261226/judge.py",
        Path(ml_alone.__file__),
        ml_alone.MANIFEST,
    )
    return {str(p.relative_to(ROOT)): digest(p) for p in files}


def readonly(db):
    # The supplied receipt and rehearsal are closed snapshots. Never ignore an outstanding WAL.
    db = Path(db).resolve(strict=True)
    if any(
        Path(str(db) + suffix).exists() and Path(str(db) + suffix).stat().st_size
        for suffix in ("-wal", "-journal")
    ):
        raise ValueError(f"uncheckpointed snapshot: {db}")
    return db.as_uri() + "?mode=ro&immutable=1"


class ResearchDB(official.Conn):
    """Read the image in page order. All indexing stays in the process-local memory copy."""

    def __init__(self, db):
        self.raw = sqlite3.connect(":memory:")
        self.raw.row_factory = sqlite3.Row
        src = sqlite3.connect(readonly(db), uri=True)
        try:
            src.backup(self.raw, pages=8192, progress=self._progress)
        finally:
            src.close()

    @staticmethod
    def _progress(status, remaining, total):
        if remaining == 0 or (total - remaining) % 32768 == 0:
            print("copied snapshot pages", total - remaining, "/", total, flush=True)

    def prepare_indexes(self):
        # Keep the original main schema, including retained ranking receipts and
        # production player/date indexes. Every target and feature query supplies
        # its own as-of boundary. This extra index accelerates those exact reads.
        self.raw.execute(f"CREATE INDEX research_rank_dates ON rankings_history(player_id, ({DATE_SQL}), id)")
        self.raw.execute("PRAGMA query_only=ON")


def tournament_dates(conn, end):
    winners = conn.execute(
        """SELECT id, match_date,source_provider,tournament_external_id,player_id,opponent_id,tour
        FROM player_match_history NOT INDEXED WHERE match_date BETWEEN '2026-01-01' AND ? AND won=1
        AND history_status='ACTIVE' AND player_id<>opponent_id
        AND source_provider IN ('tennisexplorer','jeff_sackmann','tennismylife_history') ORDER BY match_date,id""",
        (end,),
    )
    events = [
        dict(id=i, day=d, d=date.fromisoformat(d).toordinal(), src=s, ev=e, w=w, l=l, tour=tour)
        for i, d, s, e, w, l, tour in winners
    ]
    spans = {}
    for r in events:
        key = (r["src"], r["ev"], r["day"][:4])
        spans.setdefault(key, []).append(r["d"])
    ambiguous = {k for k, ds in spans.items() if max(ds) - min(ds) > 13}
    safe = [r for r in events if (r["src"], r["ev"], r["day"][:4]) not in ambiguous]
    starts = {r["id"]: date.fromordinal(k).isoformat() for r, k in zip(safe, cutoffs(safe)[0])}
    # Different providers can use different dates for the same event. Check the result again
    # on the normalized tournament date, including perspectives discarded by the 13-day rule.
    winners_by_fixture = {}
    conflicts = set()
    for r in safe:
        if r["src"] == "tennisexplorer" or not r["ev"]:
            continue
        key = (starts[r["id"]], r["tour"], *sorted((r["w"], r["l"])))
        previous = winners_by_fixture.setdefault(key, {})
        previous.setdefault(r["src"], set()).add(r["w"])
        if len(previous) > 1 and len(set.union(*previous.values())) > 1:
            conflicts.add(key)
    return starts, conflicts


def target_pairs(conn, end):
    import tennis_replay as replay

    fields = (
        "id,provider_match_id,canonical_event_key,player_id,opponent_id,match_date,"
        "tour,surface,tournament_level,tournament_external_id,round,format,won,source_provider"
    )
    rows = conn.execute(
        f"""SELECT {fields} FROM player_match_history WHERE match_date BETWEEN ? AND ?
        AND history_status='ACTIVE' AND player_id<>opponent_id
        AND source_provider IN ('jeff_sackmann','tennismylife_history') ORDER BY match_date,id""",
        ("2020-01-01", end),
    )
    pairs, dropped = replay.paired(map(dict, rows))
    # The same conservative 13-day exclusion as the original population.
    pairs, excluded = official.population(pairs, conn, last=end)
    dropped.update(excluded)
    starts, conflicts = tournament_dates(conn, end)
    # Check against all active winner records, including rows rejected during pairing.
    normalized = {}
    for r in conn.execute("""SELECT id, player_id, opponent_id, match_date FROM player_match_history
            WHERE won=1 AND history_status='ACTIVE' AND player_id<>opponent_id AND match_date<=?""", (end,)):
        mid, a, b, day = r
        normalized.setdefault(tuple(sorted((a, b))), []).append((starts.get(mid, day), mid))
    for pair in pairs:
        p, q = pair
        if p["match_date"] >= "2026-01-01":
            if not p["tournament_external_id"] or p["tournament_external_id"] != q["tournament_external_id"]:
                dropped["unverified_tournament"] += 1
                continue
            winner_id = (p if p["won"] else q)["id"]
            if winner_id not in starts:
                dropped["ambiguous_tournament_date"] += 1
                continue
            day = starts[winner_id]
            current = (date.fromisoformat(day).toordinal(), winner_id)
            if any(0 <= current[0] - date.fromisoformat(other_day).toordinal() <= 13
                   and (date.fromisoformat(other_day).toordinal(), other_id) < current
                   for other_day, other_id in normalized.get(tuple(sorted((p["player_id"], q["player_id"]))), [])):
                dropped["normalized_met_within_13_days"] += 1
                continue
            if (day, p["tour"], *sorted((p["player_id"], q["player_id"]))) in conflicts:
                dropped["conflicting_tournament_result"] += 1
                continue
            if day != p["match_date"]:
                dropped["moved_to_tournament_start"] += 1
                pair = [{**r, "match_date": day} for r in pair]
        yield pair, dropped


def training_record(conn, pair, reader=None):
    row = official.row_for(conn, pair, ranking_reader=reader)
    a, b = match_sides(row["match_id"], pair[0]["player_id"], pair[1]["player_id"])
    v2 = ml_inputs.v2_probabilities(conn, a, b, row["date"], row["surface"])
    if v2:
        row["z_rating_surface"], row["z_rating_overall"] = map(ml_inputs._logit4, v2)
    record = {c: row[c] for c in META}
    record.update({c: "" if row[c] is None else format(row[c], ".7g") for c in RAW})
    return dict(record, subject_id=a, other_id=b, has_v2=int(v2 is not None))


def make_table(db, out, as_of=DAY):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    end = min(as_of, DEV).isoformat()
    conn = ResearchDB(db)
    conn.prepare_indexes()
    official.patch(conn)
    # Reuse verified ranks across players and components for this snapshot only.
    reader = RankingReader(conn)
    reader.select = lru_cache(maxsize=150000)(reader.select)
    tmp = out / "table.csv.tmp"
    n, counts = 0, Counter()
    missing = 0
    with tmp.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, FIELDS + ["subject_id", "other_id", "has_v2"])
        writer.writeheader()
        for pair, counts in target_pairs(conn, end):
            record = training_record(conn, pair, reader)
            writer.writerow(record)
            missing += not record["has_v2"]
            n += 1
            if n % 1000 == 0:
                print(n, record["date"], flush=True)
    if not n:
        raise ValueError("empty training table")
    tmp.replace(out / "table.csv")
    write_json(
        out / "build.json",
        dict(
            rows=n,
            missing_v2=missing,
            exclusions=dict(counts),
            dev_end=end,
            snapshot=str(Path(db).resolve()),
            sha256=hashlib.sha256((out / "table.csv").read_bytes()).hexdigest(),
        ),
    )
    conn.raw.close()


def verify_table(db, table):
    """Compare stratified rows against directly indexed reads of the original snapshot."""
    from parity import historical_pair

    with table.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    old = [r for r in rows if r["date"] < "2026-01-01"]
    recent = [r for r in rows if r["date"] >= "2026-01-01"]
    rng = random.Random(20261229)
    sample = [r for group in (old, recent) for r in rng.sample(group, min(4, len(group)))]
    # This real fixture needs a compressed ranking receipt to recover the verified rank.
    sample.extend(r for r in recent if r["match_id"] == "14879" and r not in sample)
    conn = official.Conn(db)
    conn.raw.execute("PRAGMA mmap_size=1073741824")
    official.patch(conn)
    for r in sample:
        pair = historical_pair(conn, int(r["match_id"]))
        if not pair or r["date"] > pair[0]["match_date"]:
            raise ValueError(f"unverified historical pair {r['match_id']}")
        result = training_record(conn, [{**side, "match_date": r["date"]} for side in pair])
        mismatch = {k: (r[k], v) for k, v in result.items() if r[k] != str(v)}
        if mismatch:
            raise ValueError(f"cached and direct A inputs differ for {r['match_id']}: {mismatch}")
        print("verified", r["match_id"], r["date"], flush=True)
    conn.raw.close()
    if not old or not recent:
        raise ValueError("missing historical or 2026 sample")
    return [r["match_id"] for r in sample]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("db", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    if args.verify:
        write_json(args.out / "parity.json", dict(verified_ids=verify_table(args.db, args.out / "table.csv")))
    else:
        make_table(args.db, args.out)
