"""I514 read-only price coverage and aggregate accuracy of sealed predictions."""
import argparse
import json
import signal
import sys
from contextlib import closing
from pathlib import Path

PATCHES = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PATCHES / "tennis_k253_rule_20261228"))
sys.path.insert(0, str(PATCHES / "tennis_event_reuse_20261230"))
from _ro import open_ro
from incumbent import MODEL, REFREEZE, RESULTS, SCRATCH, audited_mask, gate, sha


def price_inventory(conn):
    # All captures up to the dev fence (including unlinked IDs). If there were no
    # captures at all in 2025 or earlier, there cannot be a valid MIN(id) price.
    return tuple(conn.execute("""
        SELECT MIN(date(fetched_at)), COUNT(*),
               COUNT(CASE WHEN date(fetched_at) < '2026-01-01' THEN 1 END)
        FROM odds_snapshots WHERE bookmaker='Sportsbet' AND market='match_winner'
          AND date(fetched_at) < '2026-12-01'
    """).fetchone())


def live_inventory(conn):
    # Existence screen only. A nonzero count still needs immutable identity,
    # model fingerprint, input completeness, first price and settlement checks.
    return tuple(conn.execute("""
        SELECT COUNT(*),
          COUNT(CASE WHEN json_extract(p.pricing_json,'$.pricing.model.ml_alone.used')=1 THEN 1 END),
          COUNT(CASE WHEN json_type(p.pricing_json,'$.feature_snapshot.ml_alone_inputs')='object' THEN 1 END)
        FROM matches m CROSS JOIN predictions p ON p.match_id=m.id
        WHERE m.match_date BETWEEN '2026-11-17' AND '2026-11-30'
          AND julianday(p.created_at) < julianday(m.start_time_utc)
          AND julianday(p.created_at) < julianday('2026-12-01')
    """).fetchone())


def historical_accuracy(inputs, walk, colab):
    sys.path.insert(0, str(PATCHES / "nba_mix_20261226"))
    from mix_data import boot

    archive = REFREEZE / "before/table.csv"
    audit = json.loads((PATCHES / "tennis_event_reuse_20261230/incumbent.json").read_bytes())
    if sha(archive) != audit["pre_repair_table_sha256"]:
        raise ValueError("original v2 mask fingerprint mismatch")
    rows = {int(r["match_id"]): {key: r[key] for key in ("y", "date", "z_rating_model")}
            for r in gate.csv_rows(inputs)}
    cohort = gate.scoring_rows(rows)
    logits, _, _ = gate.verified_walk_forward(rows, cohort, walk, json.loads(colab.read_bytes()))
    production = audited_mask(rows, cohort, archive)
    days = [rows[i]["date"] for i in production]
    if (len(days), len(set(days))) != (audit["paired"]["raw"]["rows"], audit["paired"]["raw"]["days"]):
        raise ValueError("paired denominator changed")
    outcomes = [gate.num(rows[i]["y"]) for i in production]
    new = [int((logits[i] >= 0) == y) for i, y in zip(production, outcomes)]
    old = [int((z >= 0) == y) for z, y in zip(production.values(), outcomes)]
    for model, hits in (("A", new), ("P", old), ("A-P", [a-b for a, b in zip(new, old)])):
        ci = boot(days, hits, draws=4000, seed=20270101)
        print(model, sum(hits), len(hits), ci["delta"], ci["ci95"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical-accuracy", action="store_true")
    args = parser.parse_args()
    signal.alarm(60)
    manifest = json.loads(gate.MANIFEST.read_bytes())["vs_production"]
    walk = MODEL / "walk_forward_pred.csv"
    paths, inputs = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    colab = RESULTS / "tennis-alone-20261227-a/attempt-1/alone.json"
    if (inputs != manifest["inputs_sha256"] or sha(walk) != manifest["walk_forward_sha256"]
            or sha(colab) != manifest["colab_result_sha256"]):
        raise ValueError("walk-forward archive fingerprint mismatch")
    dates = [r["date"] for r in gate.csv_rows([walk])]
    print("walk-forward rows, days, range:", len(dates), len(set(dates)), min(dates), max(dates))
    if args.historical_accuracy:
        historical_accuracy(paths, walk, colab)
        return
    with closing(open_ro(str(gate.DB))) as c:
        c.execute("PRAGMA threads=0")
        c.execute("PRAGMA cache_size=-8192")
        c.execute("BEGIN")
        print("first Sportsbet capture, dev captures, captures through 2025:", price_inventory(c))
        print("prematch prediction rows, marked A used, A input objects:", live_inventory(c))


if __name__ == "__main__":
    main()
