"""Offline event-reuse audit. Only the dev projection of the named closed copy is queried."""
import argparse
import csv
import gzip
import hashlib
import json
import signal
import sqlite3
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from incumbent import HERE, MODEL, REFREEZE, RESULTS, SCRATCH, gate, sha

sys.path.insert(0, str(HERE.parent / "tennis_refreeze_20261229"))
import build
import tennis_replay
import run as elo

DB = SCRATCH / "tennis-ident-20261229/copy.db"
END = "2026-11-30"
FIELDS = ("id,match_date,source_provider,source_match_ref,provider_match_id,canonical_event_key,"
          "player_id,opponent_id,tour,surface,tournament_level,tournament_external_id,round,format,won,history_status")


def projection():
    c = sqlite3.connect(":memory:", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("ATTACH ? AS snap", (build.readonly(DB),))
    c.execute("PRAGMA snap.mmap_size=1073741824")
    c.execute("PRAGMA snap.cache_size=-64000")
    print("Reading dev history projection", flush=True)
    c.execute(f"CREATE TABLE player_match_history AS SELECT {FIELDS} FROM snap.player_match_history NOT INDEXED "
              "WHERE match_date<=?", (END,))
    c.execute("CREATE UNIQUE INDEX by_id ON player_match_history(id)")
    c.execute("CREATE INDEX by_players ON player_match_history(player_id,opponent_id,match_date)")
    print("Dev history loaded", c.execute("SELECT count(*) FROM player_match_history").fetchone()[0], flush=True)
    return c


def winners(c, recent=False):
    order = "match_date,id" if recent else "match_date,ref"
    rows = c.execute(f"""SELECT id,match_date AS day, source_provider AS src,tournament_external_id AS ev,
        player_id AS w,opponent_id AS l,tour,lower(surface) AS surface,tournament_level AS level,
        coalesce(source_match_ref,provider_match_id) AS ref FROM player_match_history
        WHERE won=1 AND history_status='ACTIVE' AND player_id<>opponent_id
        AND source_provider IN ('tennismylife_history','jeff_sackmann','tennisexplorer')
        AND match_date BETWEEN ? AND ? ORDER BY {order}""", ("2026-01-01" if recent else "", END))
    return [dict(r, d=date.fromisoformat(r["day"]).toordinal()) for r in rows]


def day(num):
    return date.fromordinal(num).isoformat() if num is not None else None


def save_rows(name, rows):
    # Fixed gzip metadata permits bytewise rerun checks.
    path = HERE / (name + ".jsonl.gz")
    blob = "".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n" for r in rows)
    path.write_bytes(gzip.compress(blob.encode(), mtime=0))
    return dict(file=path.name, rows=len(rows), sha256=sha(path))


def verify_refreeze_archive():
    from math import isfinite
    package = REFREEZE / "job-b"
    result = RESULTS / "tennis-refreeze-202612b/attempt-1"
    seal = json.loads((package / "seal.json").read_bytes())
    receipt = json.loads((result / "receipt.json").read_bytes())
    spec = seal["spec"]
    table = REFREEZE / "after/table.csv"
    predictions = result / "predictions.csv"
    if (receipt["spec"] != spec or spec["dev_end"] != END or sha(table) != seal["table_sha256"]
            or sha(predictions) != receipt["pred_sha256"]
            or receipt["script_sha256"] != seal["script_sha256"]):
        raise ValueError("archived refreeze table, predictions, or worker receipt differs")
    for name, digest in spec["inputs"].items():
        if sha(package / name) != digest:
            raise ValueError(f"archived worker input differs: {name}")
    indexed = gate.read_rows([predictions])
    count = 0
    for r in gate.csv_rows([table]):
        if not build.official.FIRST <= r["date"] <= END or gate.num(r["y"]) not in (0, 1):
            raise ValueError("invalid or out-of-window archived target")
        pred = indexed.pop(int(r["match_id"]))
        if pred["date"] != r["date"] or gate.num(r["y"]) != gate.num(pred["y"]):
            raise ValueError(f"archived prediction date or label differs: {r['match_id']}")
        for field in ("z_daily", "z_annual"):
            if isfinite(gate.num(pred[field])) != ("2026-01-01" <= r["date"] <= END):
                raise ValueError(f"archived prediction missing or out of window: {r['match_id']}")
        count += 1
    if indexed or count != spec["rows"]:
        raise ValueError("archived refreeze rows differ")
    return dict(rows=count, table_sha256=seal["table_sha256"], predictions_sha256=receipt["pred_sha256"],
                seal_sha256=sha(package / "seal.json"), receipt_sha256=sha(result / "receipt.json"))


def freeze_dates(c):
    original, sums = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    source = {i: (d, s, e) for i, d, s, e in c.execute(
        "SELECT id,match_date,source_provider,tournament_external_id FROM player_match_history")}
    rows = gate.read_rows(original)
    dates = {mid: r["date"] for mid, r in rows.items()}
    missing = sum(mid not in source for mid in dates)
    changed = sum(source[mid][0] != d for mid, d in dates.items() if mid in source)
    if missing or changed:
        raise ValueError(f"activated table differs from source: {missing} missing / {changed} dates")
    # Check the official predecessor too, including the join used by the v2 replacement.
    predecessor = SCRATCH.parent / "research/tennis-dimension-table-20261224d"
    paths = sorted(predecessor.glob("tennis.*.csv"))
    raw = {i: r["date"] for i, r in gate.read_rows(paths).items()}
    predecessor_hashes = {p.name: sha(p) for p in paths}
    config = build.ROOT / ".agents/skills/shared_wong_choi/resources/dimension_daily_tennis.json"
    if predecessor_hashes != json.loads(config.read_bytes())["files"]:
        raise ValueError("official dimension table differs from its registered fingerprint")
    if raw != dates:
        raise ValueError("predecessor table has a different id/date population")
    # Deliberately broader than the bug: remove every A row from a historical
    # event/year with a >13-day span in either backbone source.
    suspect = {(key, year) for key, year in c.execute("""SELECT tournament_external_id,substr(match_date,1,4)
        FROM player_match_history WHERE match_date BETWEEN '2021-01-01' AND '2025-12-31'
        AND source_provider IN ('tennismylife_history','jeff_sackmann') AND won=1 AND history_status='ACTIVE'
        AND player_id<>opponent_id AND tournament_external_id IS NOT NULL
        GROUP BY source_provider,tournament_external_id,substr(match_date,1,4)
        HAVING julianday(max(match_date))-julianday(min(match_date))>13""")}
    stress = {i for i, d in dates.items() if (source[i][2], d[:4]) in suspect}
    del rows
    from incumbent import main as incumbent_stats
    events = winners(c, recent=True)
    old, _ = elo._linked_cutoffs(events)  # reproduce the published pre-guard computation
    safe, _ = elo.cutoffs(events)
    event_by_id = {r["id"]: (r, day(o), day(n)) for r, o, n in zip(events, old, safe)}
    pairs, _ = tennis_replay.paired(map(dict, c.execute("""SELECT * FROM player_match_history
        WHERE match_date BETWEEN '2026-01-01' AND ? AND history_status='ACTIVE' AND player_id<>opponent_id
        AND source_provider IN ('tennismylife_history','jeff_sackmann') ORDER BY match_date,id""", (END,))))
    linked = {}
    for a, b in pairs:
        mid = min(a["id"], b["id"])
        winner = a if a["won"] else b
        subject, other = gate.match_sides(mid, a["player_id"], b["player_id"])
        linked[mid] = (*event_by_id[winner["id"]], subject, other, int(winner["player_id"] == subject))
    corrected = {min(r["id"] for r in pair): pair[0]["match_date"] for pair, _ in build.target_pairs(c, END)}
    print("Matched repaired-copy perspectives and reran guarded population", flush=True)
    model = json.loads((MODEL / "manifest.json").read_bytes())
    report = dict(incumbent=dict(rows=len(dates), missing=missing, changed=changed, table_sha256=sums,
                                 historical_stress_rows=len(stress), historical_suspect_event_years=sorted(suspect),
                                 predecessor_sha256=predecessor_hashes),
                  archived_worker=verify_refreeze_archive())
    for side in ("before", "after"):
        path = REFREEZE / side / "table.csv"
        fingerprint = sha(path)
        if fingerprint != json.loads(path.with_name("build.json").read_bytes())["sha256"]:
            raise ValueError(f"{side} archive mismatch")
        counts, detail = Counter(), []
        score_days = Counter()
        all_days = set()
        displacement, valid_shift = Counter(), Counter()
        with path.open(newline="") as f:
            for r in csv.DictReader(f):
                mid, sealed = int(r["match_id"]), r["date"]
                if sealed > END:
                    raise ValueError("out-of-window sealed date")
                if sealed < "2026-01-01":
                    continue
                counts["sealed_2026"] += 1
                all_days.add(sealed)
                eligible = r["has_v2"] == "1" and r["surface"] and r["tour"] in model["tours"] and r["tier"] in model["tiers"]
                if eligible:
                    score_days[sealed] += 1
                    counts["paired_for_scoring"] += 1
                if mid not in linked:
                    counts["unmatched_on_repaired_copy"] += 1
                    detail.append(dict(id=mid, sealed=sealed, status="unmatched", paired=bool(eligible)))
                    continue
                e, legacy, guarded, a, b, y = linked[mid]
                same_sides = (int(r["subject_id"]), int(r["other_id"]), int(float(r["y"]))) == (a, b, y)
                if not same_sides:
                    if side == "after":
                        raise ValueError(f"sealed identities or label differ on repaired copy {mid}")
                    counts["different_sides_or_label_on_repaired_copy"] += 1
                if side == "after" and legacy != sealed:
                    raise ValueError(f"old cutoff fails to reproduce archived date {mid}")
                if legacy != sealed:
                    counts["legacy_date_differs_on_repaired_copy"] += 1
                if mid in corrected and corrected[mid] != guarded:
                    raise ValueError(f"guard and target table disagree {mid}")
                if guarded == sealed and mid in corrected:
                    continue
                if guarded is None:
                    reason = "unverified_event"
                elif guarded != sealed:
                    reason = "linked_cutoff_changed"
                else:
                    reason = "separate_pair_or_conflict_exclusion"
                counts[reason] += 1
                if legacy == sealed and same_sides:
                    counts[reason + "_legacy_date_and_sides_reproduced"] += 1
                counts[reason + "_paired"] += bool(eligible)
                offset = (date.fromisoformat(e["day"]) - date.fromisoformat(sealed)).days
                if reason != "separate_pair_or_conflict_exclusion":
                    displacement[offset] += 1
                    if guarded:
                        valid_shift[(date.fromisoformat(guarded) - date.fromisoformat(sealed)).days] += 1
                detail.append(dict(id=mid, source=e["src"], event=e["ev"], source_date=e["day"],
                                   sealed=sealed, corrected=corrected.get(mid), guarded=guarded,
                                   status=reason, paired=bool(eligible), legacy_reproduced=legacy == sealed,
                                   sides_and_label_reproduced=same_sides, source_minus_sealed_days=offset))
        affected = [r for r in detail if r["status"] in ("unverified_event", "linked_cutoff_changed")]
        for r in affected:
            first = date.fromisoformat(r["sealed"]) + timedelta(days=14)
            r["first_daily_fit"] = next((d for d in sorted(all_days) if d >= first.isoformat()), None)
        first = min((r["first_daily_fit"] for r in affected if r["first_daily_fit"]), default=None)
        if side == "after":
            flagged_keys = {(r["event"], r["source_date"][:4]) for r in affected}
            families = {mid for mid, (d, _, e) in source.items() if (e, d[:4]) in flagged_keys}
            incumbent = incumbent_stats(stress, {r["id"] for r in affected}, families, first)
            gate.write_json(HERE / "incumbent.json", incumbent)

        premature = {d for d in score_days if any(
            r["first_daily_fit"] and r["first_daily_fit"] <= d < r["source_date"] for r in affected)}
        report[side] = dict(paired_scoring_days_with_future_source_result=len(premature),
                            paired_scores_with_future_source_result=sum(score_days[d] for d in premature),
                            first_paired_day_with_future_source_result=min(premature, default=None),
                            table_sha256=fingerprint, counts=counts, source_minus_sealed_days=displacement,
                            guarded_minus_sealed_days=valid_shift, earliest_affected_daily_fit=first,
                            affected_used_in_daily_fit=sum(bool(r["first_daily_fit"]) for r in affected),
                            affected_in_final_fit=len(affected), affected_in_annual_2026_fit=0,
                            detail=save_rows(side, detail))
    return report


if __name__ == "__main__":
    signal.alarm(570)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=["dates", "elo"])
    mode = parser.parse_args().study
    conn = projection()
    if mode == "dates":
        out = freeze_dates(conn)
    else:
        from elo_audit import evaluate
        out = evaluate(conn, winners(conn))
    fingerprint = hashlib.sha256()
    for row in conn.execute(f"SELECT {FIELDS} FROM player_match_history ORDER BY id"):
        fingerprint.update((json.dumps(list(row), separators=(",", ":")) + "\n").encode())
    out["source"] = dict(db=str(DB), dev_end=END, fields=FIELDS, dev_projection_sha256=fingerprint.hexdigest())
    conn.close()
    gate.write_json(HERE / (mode + ".json"), out)
