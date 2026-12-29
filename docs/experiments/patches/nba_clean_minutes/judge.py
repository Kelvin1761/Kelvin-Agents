"""Local dev judge for EXP-20261229-09. No deployment decision or registration."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from itertools import groupby

import numpy as np

import corpus as C
import replay
from mix_blend import loss, predict
from mix_data import boot, code_sha
from nba_engine import featured, model
from nba_prop_training import at


def estimate(days, values):
    if len(set(days)) < 2:
        return {
            "n": len(values),
            "days": len(set(days)),
            "delta": float(np.mean(values)) if values else None,
            "ci95": None,
        }
    result = boot(np.asarray(days), np.asarray(values, dtype=float), draws=2000, seed=20261229)
    result.pop("ci_family")
    return result


def comparison(rows, name, ref, *, minutes=False):
    field = "projections" if minutes else "p"
    rows = [
        r
        for r in rows
        if r["y"] is not None and r[field].get(name) is not None and r[field].get(ref) is not None
    ]
    p = np.array([r[field][name] for r in rows])
    q = np.array([r[field][ref] for r in rows])
    y = np.array([r["y"] for r in rows])
    days = [r["date"] for r in rows]
    a, b = (np.abs(p - y), np.abs(q - y)) if minutes else (loss(p, y), loss(q, y))
    out = {
        "paired": estimate(days, list(a - b)),
        "changed": int(np.sum(abs(p - q) > 1e-10)),
        "mean_abs_change": float(abs(p - q).mean()) if len(y) else None,
        "baseline_loss": float(b.mean()) if len(b) else None,
        "candidate_loss": float(a.mean()) if len(a) else None,
    }
    if not minutes:
        idx = [i for i, r in enumerate(rows) if r["fair"] is not None]
        if idx:
            market = loss(np.array([rows[i]["fair"] for i in idx]), y[idx])
            ds = [days[i] for i in idx]
            out["fair_market"] = {
                "baseline_gap": estimate(ds, list(b[idx] - market)),
                "candidate_gap": estimate(ds, list(a[idx] - market)),
                "gap_change": estimate(ds, list(a[idx] - b[idx])),
            }
        else:
            out["fair_market"] = None
        out["raw_price_gap"] = estimate(days, list(a - loss(np.array([1 / r["price"] for r in rows]), y)))
    return out


def cards(games, name):
    candidates = [(g["tag"], g["picks"][name]) for g in games]
    before = [dict(p["before_filter"], game_tag=t) for t, p in candidates if p["before_filter"]]
    permitted = {p["game_tag"] for p in featured.daily_top(before)}
    actual = [dict(p["pick"], game_tag=t) for t, p in candidates if t in permitted and p["pick"]]
    return featured.daily_top(actual)


def selection_key(p):
    return (p["game_tag"], p["player"], p["market"], p["ou_line"], p["side"])


def selections(games, name, ref):
    matched = [g for g in games if name in g["picks"] and ref in g["picks"]]
    sgm, flip, pick_bets, old_bets, new_bets = [], [], [], [], []
    days = [g["date"] for g in matched]
    for g in matched:
        a, b = g["picks"][name], g["picks"][ref]
        sgm.append(a["sgm"] != b["sgm"])
        flip.append(a["excluded"] != b["excluded"])
    card_days = []
    for day, group in groupby(matched, key=lambda g: g["date"]):
        group = list(group)
        a, b = (set(map(selection_key, cards(group, k))) for k in (name, ref))
        card_days.append(day)
        pick_bets.append(len(a.symmetric_difference(b)))
        old_bets.append(len(b))
        new_bets.append(len(a))
    return {
        "sgm_changed_games": sum(sgm),
        "sgm_changed_share": estimate(days, sgm),
        "sgm_coverage": sum(bool(g["picks"][name]["sgm"]) for g in matched),
        "baseline_sgm_coverage": sum(bool(g["picks"][ref]["sgm"]) for g in matched),
        "filter_reason_changed": sum(flip),
        "card_changed_days": sum(v > 0 for v in pick_bets),
        "baseline_picks": sum(old_bets),
        "candidate_picks": sum(new_bets),
        "daily_card_symmetric_difference": estimate(card_days, pick_bets),
    }


def mix_arrays(rows, key):
    return {
        "stat": np.array([r["stat"] for r in rows]),
        "y": np.array([r["y"] for r in rows]),
        "price": np.array([r["price"] for r in rows]),
        "p_s4": np.array([r[key] for r in rows]),
        "p_new": np.array([r[key] for r in rows]),
    }


def alias_mix(all_rows):
    out = {}
    reference_dates = {r["date"] for r in all_rows if r["in_reference"]}
    with C.output("alias-paired.csv") as file:
        w = csv.writer(file)
        w.writerow(
            [
                "base",
                "date",
                "game_id",
                "player_id",
                "stat",
                "line",
                "alias",
                "y",
                "market_fair",
                "fixed",
                "fit_original",
                "fit_with_aliases",
            ]
        )
        for key, family in [("market_s4", "market_s4"), ("new", "market_new")]:
            rows = [
                r
                for r in all_rows
                if r[key] is not None
                and r["y"] is not None
                and r["date"] in reference_dates
                and (r["alias"] or (r["ledger"] and r["in_reference"]))
            ]
            for r in rows:
                r["p"]["mix_fixed"] = model.ms2_prob(r["stat"], r["price"], r[key])
            common = [r for r in rows if not r["alias"]]
            extra = [r for r in rows if r["alias"]]
            judged, skipped, fits = [], {}, {}
            for day in sorted({r["date"] for r in rows}):
                today = [r for r in rows if r["date"] == day]
                cutoff = min(at(r["decision"]) for r in today)
                past = [r for r in rows if r["date"] < day and r["final_at"] and at(r["final_at"]) < cutoff]
                prior = [r for r in past if not r["alias"]]
                if len({r["date"] for r in prior}) < replay.WARM:
                    skipped[day] = "warmup"
                    continue
                target = mix_arrays(today, key)
                weights = {}
                try:
                    old, weights["original"] = predict(mix_arrays(prior, key), target, family)
                    plus, weights["augmented"] = predict(mix_arrays(past, key), target, family)
                except ValueError as exc:
                    skipped[day] = str(exc)
                    continue
                fits[day] = dict(
                    n_original=len(prior),
                    n_augmented=len(past),
                    coef=weights,
                    latest_label=max(at(r["final_at"]) for r in past).isoformat(),
                )
                for r, a, b in zip(today, old, plus):
                    # Copy probabilities: the two mixture families must never share fitted values.
                    z = dict(r, p={**r["p"], "before": float(a), "after": float(b)})
                    judged.append(z)
                    w.writerow(
                        [
                            key,
                            day,
                            r["game_id"],
                            r["pid"],
                            r["stat"],
                            r["line"],
                            int(r["alias"]),
                            r["y"],
                            r["fair"],
                            r["p"]["mix_fixed"],
                            a,
                            b,
                        ]
                    )
            out[key] = {
                "common": len(common),
                "added": len(extra),
                "folds": fits,
                "skipped": skipped,
                "fixed_common": comparison(common, "mix_fixed", "mix_fixed"),
                "fixed_added": comparison(extra, "mix_fixed", "mix_fixed"),
                "fit_plus_alias_vs_original": comparison(judged, "after", "before"),
                "plus_vs_frozen": comparison(judged, "after", "mix_fixed"),
                "guard_by_stat": {
                    s: comparison([r for r in judged if r["stat"] == s], "after", "before")
                    for s in model.STATS
                },
            }
    return out


def verify_pairs(expected, results):
    if expected.keys() != results.keys():
        raise ValueError("missing or unexpected replay game")
    for game_id, g in results.items():
        src = expected[game_id]
        if src["input_sha256"] != g["input_sha256"] or (src["date"], src["snapshot"], src["decision"]) != (
            g["date"],
            g["snapshot"],
            g["decision"],
        ):
            raise ValueError("game source changed")
        src_legs = [(x["leg"]["player_id"], x["leg"]["stat"], x["leg"]["line"]) for x in src["legs"]]
        res_legs = [(x["pid"], x["stat"], x["line"]) for x in g["legs"]]
        if len(set(src_legs)) != len(src_legs) or src_legs != res_legs:
            raise ValueError("unpaired or duplicate leg")
        if src["final_at"] != g["final_at"] or any(a["y"] != b["y"] for a, b in zip(src["legs"], g["legs"])):
            raise ValueError("unpaired final outcome")
        if sorted(src["players"]) != sorted(x["pid"] for x in g["minutes"]):
            raise ValueError("unpaired minute row")
        if any(src["players"][r["pid"]]["y"] != r["y"] for r in g["minutes"]):
            raise ValueError("unpaired minute outcome")


def export_pairs(inputs, games):
    names = [mode + "_" + arm for mode in ("fixed", "refit") for arm in replay.ARMS]
    with (
        C.output("minute-pairs.csv") as mins,
        C.output("leg-pairs.csv") as legs,
        C.output("card-pairs.jsonl") as cards_file,
    ):
        w, v = csv.writer(mins), csv.writer(legs)
        keys = ["date", "game_id", "snapshot", "player_id"]
        w.writerow(
            keys
            + [
                "team",
                "actual_minutes",
                "base_minutes",
                "proxy_persistent",
                "sealed_persistent",
                "proxy_first",
                "proxy_first_bench",
                "proxy_return",
                "proxy_return_bench",
                "sealed_first",
                "sealed_first_bench",
                "sealed_return",
                "sealed_return_bench",
            ]
            + names
            + ["m2_minutes_" + name for name in names]
        )
        v.writerow(
            keys
            + [
                "stat",
                "line",
                "over_won",
                "label_issue",
                "alias",
                "in_ledger",
                "fair_over",
                "sealed_s4",
                "sealed_s4_calibration",
                "reference_ms4",
                "reference_new",
                "frozen_new",
            ]
            + names
        )
        for day, daily in groupby(games, key=lambda g: g["date"]):
            daily = list(daily)
            sets = {
                name: [g for g in daily if name in g["picks"]] for name in [*names, "alias", "buffer_only"]
            }
            card = {
                name: [list(selection_key(p)) for p in cards(available, name)]
                for name, available in sets.items()
                if available
            }
            cards_file.write(
                json.dumps({"date": day, "games": [g["game_id"] for g in daily], "cards": card}) + "\n"
            )
            for g in daily:
                base = [day, g["game_id"], g["snapshot"]]
                for row in g["minutes"]:
                    pid = row["pid"]
                    src = inputs[g["game_id"]]["players"][pid]
                    w.writerow(
                        [
                            *base,
                            pid,
                            src["team"],
                            row["y"],
                            src["base"],
                            src["old2"][20],
                            src["clean2"][20],
                            *src["old3"],
                            *src["clean3"],
                            *(row["projections"].get(n) for n in names),
                            *(row["m2_minutes"].get(n) for n in names),
                        ]
                    )
                for r in g["legs"]:
                    v.writerow(
                        [
                            *base,
                            r["pid"],
                            r["stat"],
                            r["line"],
                            r["y"],
                            r["label_issue"],
                            r["alias"],
                            r["ledger"],
                            r["fair"],
                            r["s4"],
                            r["calib_s4"],
                            r["ref"],
                            r["ref_new"],
                            r["new"],
                            *(r["p"].get(n) for n in names),
                        ]
                    )


def parity(legs, calculated, reference):
    pairs = [
        (r[calculated], r[reference]) for r in legs if r[calculated] is not None and r[reference] is not None
    ]
    diff = [abs(p - q) for p, q in pairs]
    return {"n": len(pairs), "max": max(diff, default=None), "over_1e-6": sum(d > 1e-6 for d in diff)}


def main():
    inputs = {g["game_id"]: g for g in replay.read_games()}
    with (C.OUT / "paired.jsonl").open() as f:
        games = [json.loads(l) for l in f]
    unique = {g["game_id"]: g for g in games}
    if len(games) != len(unique):
        raise ValueError("duplicate paired game")
    verify_pairs(inputs, unique)
    export_pairs(inputs, games)
    mins, legs = [], []
    for g in games:
        for name, rows in [("minutes", mins), ("legs", legs)]:
            for row in g[name]:
                rows.append({**row, **{k: g[k] for k in ("date", "game_id", "decision", "final_at")}})
    minute_legs = [r for r in legs if not r["alias"]]
    for r in legs:
        r["clean_ms4"] = r["p"]["fixed_clean"]
        # In this separate calibration arm the original ledger legs keep the
        # previously reconstructed S4 inputs; only verified alias legs are added.
        r["market_s4"] = r["calib_s4"] if r["alias"] else r["ref_s4"]
    with (C.OUT / "coverage.csv").open() as f:
        coverage_rows = list(csv.DictReader(f))
    coverage = Counter(r["details"] if r["status"] != "rebuilt" else "rebuilt" for r in coverage_rows)
    partial_days = {r["date"] for r in coverage_rows if r["status"] != "rebuilt"}
    complete = [g for g in games if g["date"] not in partial_days]
    out = {
        "coverage": dict(coverage),
        "games": len(games),
        "days": len({g["date"] for g in games}),
        "minutes": len(mins),
        "frozen_sha256": code_sha(),
        "observed_live_formula": dict(
            Counter(replay.L.Leg(**r["leg"]).live_formula for g in inputs.values() for r in g["legs"])
        ),
        "official_sources": dict(
            Counter(str(r["leg"]["official_source"]) for g in inputs.values() for r in g["legs"])
        ),
        "minutes_played": sum(r["y"] is not None for r in mins),
        "legs": len(legs),
        "leg_label_issues": dict(Counter(r["label_issue"] for r in legs if r["label_issue"])),
        "leg_label_conflicts": sum(r["label_issue"] == "ledger_espn_disagree" for r in legs),
        "eligible_m3_legs": sum(r["clean_ms4"] is not None for r in legs),
        "known_new_base_games": sum(g["picks"]["fixed_clean"]["complete_new"] for g in games),
        "parity": {
            "prior_dev_ms4": parity(legs, "clean_ms4", "ref"),
            "prior_dev_new": parity(legs, "new", "ref_new"),
            "role_probe_vs_reference_s4": parity(legs, "calib_s4", "ref_s4"),
        },
        "arms": {},
        "alias_selection": selections(games, "alias", "fixed_clean"),
        "buffer_only_selection": selections(games, "buffer_only", "fixed_proxy"),
    }
    for mode in ["fixed", "refit"]:
        m2_rows = [dict(r, projections=r["m2_minutes"]) for r in mins]
        out[mode + "_m2_standalone"] = comparison(m2_rows, mode + "_m2", mode + "_proxy", minutes=True)
        for arm in ("m2", "m3", "clean"):
            name, ref = mode + "_" + arm, mode + "_proxy"
            out["arms"][name] = {
                "minutes": comparison(mins, name, ref, minutes=True),
                "ms4": comparison(minute_legs, name, ref),
                "by_stat": {
                    s: comparison([r for r in minute_legs if r["stat"] == s], name, ref) for s in model.STATS
                },
                "selection": selections(games, name, ref),
                "complete_day_selection": selections(complete, name, ref),
            }
    comparable = []
    for g in games:
        scenarios = {k: p["fixed_new_scenario"] for k, p in g["picks"].items() if "fixed_new_scenario" in p}
        if scenarios:
            comparable.append(dict(g, picks=scenarios))
    out["fixed_new_sensitivity"] = selections(comparable, "fixed_clean", "fixed_proxy")
    out["clean_refit_vs_clean_fixed"] = {
        "minutes": comparison(mins, "refit_clean", "fixed_clean", minutes=True),
        "ms4": comparison(minute_legs, "refit_clean", "fixed_clean"),
    }
    out["alias_mix"] = alias_mix(legs)
    out["raw_alias_legs"] = len([r for r in legs if r["alias"]])
    out["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in C.result_files()}
    out["clean_refit_loss_interpretation"] = {}
    for metric, values in out["clean_refit_vs_clean_fixed"].items():
        ci = values["paired"]["ci95"]
        out["clean_refit_loss_interpretation"][metric] = (
            "樣本不足"
            if ci is None
            else "誤差增加"
            if ci[0] > 0
            else "誤差減少"
            if ci[1] < 0
            else "區間包含零"
        )
    with C.output("verdict.json") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, allow_nan=False)
    print("乾淨資料向前重擬合對固定係數", out["clean_refit_loss_interpretation"])


if __name__ == "__main__":
    main()
