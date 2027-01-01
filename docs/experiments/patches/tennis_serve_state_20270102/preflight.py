"""Design-power check using old dev errors and identity-free development counts only."""
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import NormalDist, mean, stdev

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "tennis-wong-choi/src"))
sys.path.insert(0, str(HERE.parent / "tennis_market_20270101"))
from study import cluster_se
from sources import sha
from tennis_wc.model.history import active_clause

DB = "file:/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro"
PILOT = HERE.parent / "tennis_rebuild2/stage1/r2_predictions.jsonl"
FIRST_A, END = "2023-04-10", "2024-01-01"
PUBLISHED_A = 8979
NORMAL = NormalDist()


def week(day):
    return date.fromisoformat(day).isocalendar()[:2]


def opportunity(conn):
    """All potentially pairable rows, before matching, rule, completion and A gates."""
    rows = conn.execute(
        f"""SELECT match_date, COUNT(*) FROM player_match_history
            WHERE {active_clause()} AND tour IN ('ATP','WTA') AND format='BO3'
              AND match_date >= ? AND match_date < ? GROUP BY match_date""",
        (FIRST_A, END),
    )
    counts = Counter()
    for day, sides in rows:
        counts[week(day)] += sides // 2
    return counts


def historical_errors():
    # The published r2 file is exclusively 2023 ATP dev; no current outcomes or prices used.
    if sha(PILOT) != "ac2e0a49f1ecb6437853c921ca3a04f81360ce280d8c9b93e52854408a801631":
        raise ValueError("pilot fingerprint mismatch")
    by_week = defaultdict(list)
    with PILOT.open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["date"][:4] != "2023":
                raise ValueError("unexpected date in sealed 2023 pilot")
            by_week[week(row["date"])].append(math.log(row["heuristic"] / row["joint"]))
    return by_week


def effective_clusters(counts):
    return sum(counts) ** 2 / sum(n * n for n in counts)


def design(history, opportunities, cap=PUBLISHED_A):
    old = [v for block in history.values() for v in block]
    sizes = [len(block) for block in history.values()]
    n = min(cap, sum(opportunities.values()))
    if n <= 0 or len(history) < 2 or not all(math.isfinite(v) for v in old):
        raise ValueError("missing opportunities or invalid pilot")
    center = mean(old)
    groups = len(history)
    block_ids = np.repeat(np.arange(groups), sizes)
    old_se = cluster_se(block_ids, np.asarray(old))
    if old_se <= 0 or stdev(old) <= 0:
        raise ValueError("unidentified historical error scale")
    past_weeks = effective_clusters(sizes)
    next_weeks = effective_clusters(list(opportunities.values()))
    projected = old_se * max(math.sqrt(len(old) / n), math.sqrt(past_weeks / next_weeks))
    iid = stdev(old) / math.sqrt(n)
    scenarios = {}
    for gain in (0.01544, 0.0032):
        scenarios[str(gain)] = {
            "week_marginal": NORMAL.cdf(gain / projected - NORMAL.inv_cdf(0.975)),
            "week_holm_first": NORMAL.cdf(gain / projected - NORMAL.inv_cdf(1 - 0.05 / 12)),
            "iid_marginal": NORMAL.cdf(gain / iid - NORMAL.inv_cdf(0.975)),
        }
    return dict(
        pilot_matches=len(old), pilot_weeks=groups, pilot_effective_weeks=past_weeks,
        old_mean=center, old_week_se=old_se, opportunity_pairs_upper=sum(opportunities.values()),
        opportunity_weeks=len(opportunities), opportunity_effective_weeks=next_weeks,
        max_a=n, projected_week_se=projected, iid_se=iid, scenarios=scenarios,
        necessary_power_pass=scenarios["0.01544"]["week_marginal"] >= 0.5,
    )


if __name__ == "__main__":
    with sqlite3.connect(DB, uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        report = design(historical_errors(), opportunity(db))
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
