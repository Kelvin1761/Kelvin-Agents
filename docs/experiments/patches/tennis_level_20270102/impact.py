"""I600. Pair the frozen A on dev and replay issued prices. All input DB connections are read-only."""

import argparse
import csv
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tennis-wong-choi/src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tennis_mlalone_20261227"))
from parity import witnessed_round
from tennis_wc.model import match, match_pricing, ml_alone
from tennis_wc.model.features import ml_inputs as ml
from tennis_wc.model.features.round_labels import normalise_round
from tennis_wc.model.features.round_performance import calculate_round_stats
from tennis_wc.model.features.tournament_level import calculate_tournament_level_stats
from tennis_wc.select.seal_replay import price_from_evidence
from tennis_wc.select import featured
from tennis_wc.publish.daily_view import _pct

END = "2026-11-30"
SINCE = "2026-12-27T13:00:00Z"  # Dec 28 at midnight in Sydney
UNTIL = "2027-01-01T16:00:00Z"
EDGES = {
    "tournament_level_edge": "z_level_edge",
    "serve_return_edge": "z_serve_edge",
    "round_performance_edge": "z_round_edge",
}


def readonly(path):
    conn = sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def ignore_rank(*args):
    # Rank summaries are unused by these four columns.
    return None


@lru_cache(maxsize=4096)
def player_fields(conn, pid, day, surface, level, rnd, repaired):
    level_of = ml._history_level if repaired else None
    opts = dict(persist=False, connection=conn, rank_at=ignore_rank, history_level=level_of)
    when = date.fromisoformat(day)
    tier = calculate_tournament_level_stats(pid, level, surface, when, "LAST_52_WEEKS", **opts)
    rounds = (
        {} if rnd == "UNKNOWN" else calculate_round_stats(pid, rnd, level, surface, when, "LAST_52_WEEKS", **opts)
    )
    n = ml.raw_facts(
        conn,
        pid,
        day,
        surface,
        level,
        history_level=level_of,
        ranking_reader=SimpleNamespace(historical_rank=ignore_rank),
    )["z_level_n"]
    return dict(tournament_level_stats=tier, round_stats=rounds), n


def fields(conn, row, a, b, raw_round, *, repaired):
    level = ml.frozen_level(row["tier"], raw_round, row["tour"]) if repaired else row["tier"]
    rnd = ml.frozen_round(raw_round) if repaired else normalise_round(raw_round)
    if level is None:
        return None
    (pa, na), (pb, nb) = [player_fields(conn, p, row["date"], row["surface"], level, rnd, repaired) for p in (a, b)]
    components = match._component_probabilities(dict(player_a=pa, player_b=pb, match_context={"round": rnd}))
    return dict(
        tier=level,
        z_level_n=ml._g7(na - nb),
        **{
            EDGES[c.name]: ml._g7(c.probability - 0.5) if match._is_active_component(c) else None
            for c in components
            if c.name in EDGES
        },
    )


def probability(model, row):
    return 1 / (1 + math.exp(-ml_alone.score(ml_alone.features(row, model), model)))


def losses(y, p):
    return -math.log(p if y else 1 - p)


def report(pairs):
    # 95% paired percentile interval, sampling whole tournament-start dates.
    groups = defaultdict(list)
    for day, y, before, after in pairs:
        groups[day].append([losses(y, before), losses(y, after), before, after, abs(after - before)])
    n = np.array([len(v) for v in groups.values()])
    sums = np.array([np.sum(v, axis=0) for v in groups.values()])
    means = sums.sum(axis=0) / sum(n)
    diff = np.column_stack((sums[:, 1] - sums[:, 0], sums[:, 3] - sums[:, 2], sums[:, 4]))
    draws = np.random.default_rng(20270102).multinomial(len(n), np.full(len(n), 1 / len(n)), size=10000)
    ci = np.quantile((draws @ diff) / (draws @ n)[:, None], [0.025, 0.975], axis=0).T
    return dict(
        n=len(pairs),
        days=len(n),
        loss_before=means[0],
        loss_after=means[1],
        loss_delta=means[1] - means[0],
        loss_delta_ci=ci[0].tolist(),
        p_before=means[2],
        p_after=means[3],
        signed_delta_ci=ci[1].tolist(),
        abs_delta=means[4],
        abs_delta_ci=ci[2].tolist(),
        max_abs_delta=max(abs(a - b) for _, _, a, b in pairs),
        changed=sum(abs(a - b) > 1e-12 for _, _, a, b in pairs),
    )


def dev(conn, table, model):
    meta = json.loads((table.parent / "build.json").read_text())
    assert meta["dev_end"] == END and hashlib.sha256(table.read_bytes()).hexdigest() == meta["sha256"]
    pairs, exposed, draws, excluded = [], [], defaultdict(list), Counter()
    with table.open() as f:
        for raw in csv.DictReader(f):
            day = raw["date"]
            if not "2026-01-01" <= day <= END:
                continue
            if raw["has_v2"] != "1" or not raw["surface"]:
                excluded["missing_v2_or_surface"] += 1
                continue
            row = {k: (float(v) if v else None) if k.startswith("z_") else v for k, v in raw.items()}
            a, b, y = int(raw["subject_id"]), int(raw["other_id"]), int(raw["y"])
            h = conn.execute(
                """SELECT player_id,opponent_id,won,round,tour,tournament_level FROM player_match_history
                                WHERE id=? AND match_date BETWEEN '2026-01-01' AND ?""",
                (raw["match_id"], END),
            ).fetchone()
            assert h and {a, b} == set(h[:2]) and (h["won"] if h["player_id"] == a else 1 - h["won"]) == y
            assert h["tour"] == row["tour"] and h["tournament_level"] == row["tier"]
            before = probability(model, row)
            after = before
            if row["tier"] == "UNKNOWN" or row["tier"] in ml.ATP_QUALIFIER_TIERS:
                old = fields(conn, row, a, b, h["round"], repaired=False)
                if any(row[k] != v for k, v in old.items()):
                    raise ValueError(f"dev baseline mismatch {raw['match_id']}: {old} vs {[row[k] for k in old]}")
                new = fields(conn, row, a, b, h["round"], repaired=True)
                if new is None:
                    excluded["ambiguous_no_sealed_formula"] += 1
                    continue
                after = probability(model, row | new)
                if row["tier"] in ml.ATP_QUALIFIER_TIERS:
                    exposed.append((day, y, before, after))
                    draws["qualifiers" if new["tier"] != "UNKNOWN" else "main_draw"].append(exposed[-1])
            pairs.append((day, y, before, after))
            if len(pairs) % 1000 == 0:
                print("paired", len(pairs), flush=True)
    print(
        json.dumps(
            dict(
                all=report(pairs),
                explicit_atp250_500=report(exposed),
                by_draw={k: report(v) for k, v in draws.items()},
                excluded=excluded,
            ),
            indent=2,
        )
    )


def card_ids(card_root, versions):
    """Match only explicit probabilities in the immutable daily reports to the then-current prediction."""
    ids, snapshots = set(), 0
    for folder in sorted(card_root.glob("* Tennis Analysis")):
        day = folder.name.split()[0]
        if not "2026-12-28" <= day <= "2027-01-02":
            continue
        for path in sorted(folder.glob("_prediction_snapshots/*/Tennis_Daily_Report.txt")):
            manifest = json.loads((path.parent / "manifest.json").read_text())
            stamp = featured._utc(manifest["created_at"])
            if not featured._utc(SINCE) <= stamp <= featured._utc(UNTIL):
                continue
            blob = path.read_bytes()
            assert any(
                f["name"] == path.name and f["sha256"] == hashlib.sha256(blob).hexdigest() for f in manifest["files"]
            )
            snapshots += 1
            for line in blob.decode().split("值得考慮嘅注")[0].splitlines():
                if "｜模型 " not in line or " vs " not in line:
                    continue
                header, tail = line.split("｜模型 ", 1)
                names = header.split("｜")[0].strip().split(None, 1)[1]
                pick = tail.split("｜")[0]
                candidates = [
                    (when, i)
                    for i, (d, when, players, display, _) in versions.items()
                    if d == day and when <= stamp and names == players
                ]
                if not candidates:
                    raise ValueError(f"No matching pre-report prediction: {line}")
                latest = max(candidates)[1]
                if versions[latest][-2] != pick:
                    raise ValueError(f"Sealed report disagrees with latest match price: {line}")
                ids.add(latest)
    if not snapshots or not ids:
        raise ValueError("No dated report snapshots")
    return ids, snapshots


def reprice(prop, evidence, p):
    rows = price_from_evidence(evidence, prop["match_date"], p)
    return next((r for r in rows if all(r[k] == prop[k] for k in ("market_key", "selection", "side", "line"))), None)


def issued(conn, card_root, model):
    pred, prop_probabilities, fixtures = {}, {}, {}
    rounds, versions = Counter(), {}
    for r in conn.execute(
        "SELECT id,match_id,created_at,pricing_json FROM predictions WHERE created_at BETWEEN ? AND ? ORDER BY id",
        (SINCE, UNTIL),
    ):
        blob = json.loads(r["pricing_json"])
        fx, snap, priced = blob["fixture_at_prediction"], blob["feature_snapshot"], blob["pricing"]["model"]
        assert fx["id"] == r["match_id"] and featured._utc(r["created_at"]) < featured._utc(fx["start_time_utc"])
        fixtures[r["match_id"]] = (fx["match_date"], *sorted((fx["player_a_id"], fx["player_b_id"])))
        before = after = priced["player_a_probability"]
        ml_info = priced.get("ml_alone") or {"used": False}
        if ml_info["used"]:
            row = snap["ml_alone_inputs"]
            assert ml_info["model_sha256"] == model["sha256"] and abs(probability(model, row) - before) < 1e-12
            rnd = witnessed_round(conn, fx, snap["match_context"], r["created_at"])
            rounds[(row["tier"], rnd)] += 1
            old = fields(conn, row, fx["player_a_id"], fx["player_b_id"], rnd, repaired=False)
            assert all(row[k] == v for k, v in old.items()), (r["id"], old, {k: row[k] for k in old})
            new = fields(conn, row, fx["player_a_id"], fx["player_b_id"], rnd, repaired=True)
            after = ml_info["formula_probability"] if new is None else probability(model, row | new)
        pred[r["id"]] = (r["match_id"], before, after, ml_info["used"])
        prop_prices, displays = [], []
        for probability_a in (before, after):
            probabilities = {"player_a_probability": probability_a, "player_b_probability": 1 - probability_a}
            with patch.object(match_pricing, "predict_match_probability", return_value=probabilities):
                price = match_pricing.price_match_snapshot(snap)
            p = price["model_probability"]
            prop_prices.append(1 - p if price["selection_side"] == "player_b" else p)
            name = price["selection_name"] if p is not None else snap["player_a"]["name"]
            displays.append(f"{name} {_pct(p if p is not None else probability_a)}")
        versions[r["id"]] = (
            fx["match_date"],
            featured._utc(r["created_at"]),
            f"{snap['player_a']['name']} vs {snap['player_b']['name']}",
            *displays,
        )
        prop_probabilities[r["id"]] = prop_prices
    issued_ids, snapshots = card_ids(card_root, versions)
    print("dated immutable cards", snapshots)
    for label, ids in (("stored", pred.keys()), ("issued_on_card", issued_ids)):
        pool = {i: pred[i] for i in ids}
        changed = [
            (i, mid, after - before) for i, (mid, before, after, _) in pool.items() if abs(after - before) > 1e-12
        ]
        print(
            label,
            len(pool),
            "fixture IDs",
            len({v[0] for v in pool.values()}),
            "pair-days",
            len({fixtures[v[0]] for v in pool.values()}),
            "A",
            sum(v[3] for v in pool.values()),
            "changed pair-days",
            len({fixtures[mid] for _, mid, _ in changed}),
            "changed versions",
            sorted(changed),
        )
        changed_display = [pred[i][0] for i in pool if versions[i][-1] != versions[i][-2]]
        print(
            "display change versions",
            len(changed_display),
            "pair-days",
            len({fixtures[mid] for mid in changed_display}),
        )
    print("used raw draws", repr(rounds))
    picks, failed = [], []
    for r in conn.execute(
        "SELECT id,rule,featured_at,frozen_evidence_json FROM featured_picks WHERE featured_at BETWEEN ? AND ? AND rule=?",
        (SINCE, UNTIL, featured.K253_RULE),
    ):
        prop = json.loads(r["frozen_evidence_json"])["prop"]
        evidence = json.loads(prop["pricing_evidence_json"])
        mid, old, new, _ = pred[evidence["match_prediction_id"]]
        old, new = prop_probabilities[evidence["match_prediction_id"]]
        original = evidence["replay_inputs"]["p_a"]
        assert mid == prop["match_id"] and abs(original - old) < 1e-12
        base = reprice(prop, evidence, original)
        keys = ("model_prob_raw", "blended_prob", "ev", "edge", "is_value", "decimal_odds")
        assert all(base[k] == prop[k] for k in keys), r["id"]
        candidate = reprice(prop, evidence, new) if abs(old - new) > 1e-12 else base

        def eligible(x):
            if (
                not x
                or not x["is_value"]
                or not featured.meets_formal_profile(
                    x["market_key"],
                    x["model_prob_raw"],
                    x["blended_prob"],
                    x["decimal_odds"],
                    evidence["source_quality"],
                    x["edge"],
                    x["ev"],
                )
            ):
                return False
            candidate = featured.Candidate(
                prop["id"],
                mid,
                x["market_key"],
                x["selection"],
                x["match_label"],
                evidence["fixture"]["start_time_utc"],
                x["decimal_odds"],
                x["edge"],
                x["ev"],
                x["model_prob_raw"],
            )
            return bool(
                featured.rule_pool(conn, [candidate], prop["match_date"], r["featured_at"], rule_override=r["rule"])
            )

        assert eligible(base)
        if not eligible(candidate):
            failed.append(r["id"])
        picks.append(r["id"])
    print("replayed K253", picks, "ineligible", failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["dev", "issued"])
    parser.add_argument("db", type=Path)
    parser.add_argument("artifact", type=Path, help="dev table.csv or dated daily-report parent")
    args = parser.parse_args()
    frozen, why = ml_alone.load()
    if not frozen:
        raise ValueError(why)
    with closing(readonly(args.db)) as connection:
        (dev if args.mode == "dev" else issued)(connection, args.artifact, frozen)
