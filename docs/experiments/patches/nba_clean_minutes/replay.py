"""Paired fixed and expanding-day replay using immutable research inputs."""

from __future__ import annotations

import hashlib
import json
import mmap
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from functools import lru_cache
from itertools import groupby

import numpy as np
import corpus as C
from nba_engine import banker, featured, legs as L, model, new_base
from nba_market_ledger import devig_two_way_proportional
from nba_minutes import RATIO_CLIP, load_m3_coefficients
from nba_prop_training import at

ARMS = {
    "proxy": ("old2", "old3"),
    "m2": ("clean2", "old3"),
    "m3": ("old2", "clean3"),
    "clean": ("clean2", "clean3"),
}
FIXED = (model.config()["minutes_m2"]["coefficients"], load_m3_coefficients()[1])
WARM = 6


def read_games():
    seen = set()
    with (C.OUT / "games.jsonl").open() as f:
        for line in f:
            g = json.loads(line)
            day = date.fromisoformat(g["date"])
            if (
                not C.dev(day)
                or g["game_id"] in seen
                or at(g["decision"]).astimezone(C.SYD).date() != day - timedelta(days=1)
            ):
                raise ValueError("invalid or duplicate dev game")
            seen.add(g["game_id"])
            g["input_sha256"] = hashlib.sha256(line.encode()).hexdigest()
            yield g


def frozen_tails(games):
    path = C.PUBLIC_FEATURES
    keys, features = [], []
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as blob:
        for g in games:
            needed = {r["leg"]["player_id"] for r in g["legs"]}
            for pid, row in C.dated_features(blob, g).items():
                if pid in needed:
                    keys.append((g["game_id"], pid))
                    features.append(row)
    frozen = new_base.load_model()
    result = {}
    for i in range(0, len(keys), 256):
        result.update(zip(keys[i : i + 256], frozen.distributions(features[i : i + 256])))
    return result


def fit(rows, arm):
    k2, k3 = ARMS[arm]
    x = np.array([r[k2] for r in rows])
    z = np.array([r[k3] for r in rows])
    y = np.array([r["y"] for r in rows])
    b, _, rank2, _ = np.linalg.lstsq(x, y, rcond=None)
    # The original M3 fit uses the un-clipped OLS M2 residual. Clip only at inference.
    c, _, rank3, _ = np.linalg.lstsq(z, y - x @ b, rcond=None)
    return (b.tolist(), c.tolist()), [int(rank2), int(rank3)]


def training(history, day, cutoff):
    return [
        g
        for g in history
        if g["date"] < day
        and g["final_at"]
        and at(g["final_at"]) < cutoff
        and any(r["y"] is not None for r in g["players"].values())
    ]


def training_row(row, confirmations, cutoff):
    """Only the legacy control looks forward. Mask subsequent returns still unknown at this fit."""
    pending = sum(value for value, stamp in confirmations if at(stamp) >= cutoff)
    if not pending:
        return row
    first, first_bench, returning, returning_bench = row["old3"]
    if pending > row["inferred"] + 1e-8 or pending > first + 1e-8:
        raise ValueError("unmatched return confirmation")
    known = max(0.0, first - pending)
    return dict(row, old3=[known, known if first_bench else 0.0, returning, returning_bench])


def minutes(r, arm, coefficients):
    k2, k3 = ARMS[arm]
    base = r["base"]
    raw = sum(a * b for a, b in zip(coefficients[0], r[k2])) / base
    m2 = min(max(raw, RATIO_CLIP[0]), RATIO_CLIP[1])
    m3 = m2 + sum(a * b for a, b in zip(coefficients[1], r[k3])) / base
    return m2, m3


@lru_cache(maxsize=8)
def identity(formula):
    if formula == "legacy":
        return model.legacy_probability_model_id()
    if formula == "c":
        return model.c_probability_model_id()
    return model.probability_model_id(mode=formula)


def leg_key(leg):
    return leg.player_id, leg.stat, leg.line


def select(legs, odds, phase):
    combo, _ = banker.select_c(legs, phase)
    side = [
        {
            "player": l.player,
            "market": L.MARKET[l.stat],
            "line": l.line,
            "probability_model_id": identity(l.live_formula),
            "minutes_ratio": l.minutes_ratio,
            "minutes_ratio_m2": l.minutes_ratio_m2,
            "minutes_ratio_m3": l.minutes_ratio_m3,
            "explain": {"expect": l.expect},
        }
        for l in legs
    ]
    pick = featured.game_pick(odds, legs, prob="p_official")
    kept, _, excluded = featured.v3_day([pick] if pick else [], {None: {"legs": side}})
    fill = featured.backfill_pick(odds, legs, side, "p_official", v3=True) if excluded else None
    return {
        "sgm": sorted(leg_key(l) for l in combo),
        "pick": (kept or [fill])[0],
        "before_filter": pick,
        "excluded": excluded[0]["reason"] if excluded else None,
    }


def prob(mu, stat, line, ratio):
    if mu is None or ratio <= 0:
        return None
    scaled = max(mu * ratio, 0.05)
    return model.nb_tail(line, scaled, model.nb_dispersion(scaled, stat))


def replay_game(g, fitted, tails):
    forecasts = {"fixed_" + arm: (arm, FIXED) for arm in ARMS}
    forecasts.update({"refit_" + arm: (arm, coef) for arm, coef in fitted.items()})
    line_rows, minute_rows, picks = [], [], {}
    by_pid = {}
    for pid, r in g["players"].items():
        values = {k: minutes(r, arm, coef) for k, (arm, coef) in forecasts.items()}
        by_pid[pid] = values
        minute_rows.append(
            dict(
                pid=pid,
                y=r["y"],
                m2_minutes={k: v[0] * r["base"] for k, v in values.items()},
                projections={k: v[1] * r["base"] for k, v in values.items()},
            )
        )
    odds = {"player_props_two_way": g["ou"]}
    groups = defaultdict(list)
    for item in g["legs"]:
        raw = item["leg"]
        mu, pid = item["mu"], raw["player_id"]
        pmf = tails.get((g["game_id"], pid), {}).get(raw["stat"])
        new = new_base.tail(pmf, raw["line"]) if pmf is not None else None
        pk = dict(
            pid=pid,
            stat=raw["stat"],
            line=raw["line"],
            name=raw["player"],
            y=item["y"],
            price=raw["price"],
            alias=item["alias"],
            ledger=item["ledger"],
            label_issue=item.get("label_issue"),
            in_reference=item["in_reference"],
            archive_nbacom_id=item["archive_nbacom_id"],
            ref=item["ref_p_ms4"],
            ref_new=item["new"],
            new=new,
        )
        pk["fair"] = None
        cat = next(c for c, s in L.CATEGORY.items() if s == raw["stat"])
        for val, prices in g["ou"].get(cat, {}).get(raw["player"], {}).items():
            if float(val) == raw["line"] - 0.5:
                pk["fair"] = devig_two_way_proportional(float(prices["over"]), float(prices["under"]))
        pk["p"] = {}
        for name in forecasts:
            l = L.Leg(**raw)
            if pid in by_pid:
                m2, m3 = by_pid[pid][name]
                l.minutes_ratio_m2, l.minutes_ratio_m3 = round(m2, 4), round(m3, 4)
                l.p_s3 = prob(mu, l.stat, l.line, m2)
                l.p_s4 = prob(mu, l.stat, l.line, m3)
                l.p_ms3 = model.ms2_prob(l.stat, l.price, l.p_s3)
                l.p_ms4 = model.ms2_prob(l.stat, l.price, l.p_s4)
            if name == "fixed_clean":
                for field in ("p_ms4", "minutes_ratio_m2", "minutes_ratio_m3"):
                    actual, expected = getattr(l, field), raw[field]
                    if actual != expected and (None in (actual, expected) or abs(actual - expected) > 1e-10):
                        raise ValueError(f"live replay mismatch {g['game_id']} {pid} {field}")
                pk["s4"] = l.p_s4
                pk["calib_s4"] = item["calib_s4"]
                pk["ref_s4"] = item["ref_s4"]
            pk["p"][name] = l.p_ms4
            groups[name].append((l, item["alias"], new))
        line_rows.append(pk)
    # The primary minute experiment holds the historical name universe constant.
    # Repeat selection with aliases as a separate fixed clean arm.
    # Replay the same original candidates and same probabilities through only the v3 minutes buffer.
    groups["buffer_only"] = [
        (
            replace(old, minutes_ratio_m2=clean.minutes_ratio_m2, minutes_ratio_m3=clean.minutes_ratio_m3),
            alias,
            new,
        )
        for (old, alias, new), (clean, _, _) in zip(groups["fixed_proxy"], groups["fixed_clean"])
    ]
    selection_cache = {}
    for name, group in [*groups.items(), ("alias", groups["fixed_clean"])]:
        items = [(l, new) for l, added, new in group if name == "alias" or not added]
        complete = bool(items) and all(new is not None for l, new in items)
        legs = [l for l, _ in items]

        def selected():
            key = tuple(
                (
                    leg_key(l),
                    l.live_formula,
                    l.p_final,
                    l.p_official,
                    l.official_source,
                    l.official_reason,
                    l.minutes_ratio,
                    l.minutes_ratio_m2,
                    l.minutes_ratio_m3,
                )
                for l in legs
            )
            if key not in selection_cache:
                selection_cache[key] = select(legs, odds, g["phase"])
            return selection_cache[key]

        # The primary card only sees the availability recorded by build_legs on the
        # decision package. A later played-player feature table cannot choose a fallback.
        for l, _ in items:
            l._p_official = (
                model.ms2_prob(l.stat, l.price, l.p_new_base) if l.official_source == "new_base" else None
            )
        picks[name] = dict(selected(), complete_new=complete)
        # A separate sensitivity check holds new probabilities fixed. Where tails are
        # missing this scenario is unknown; never convert that into a legacy decision.
        if complete and name != "buffer_only":
            saved = [(l._p_official, l.official_source, l.official_reason) for l in legs]
            for l, new in items:
                l._p_official = model.ms2_prob(l.stat, l.price, new) if l.live_formula == "m3" else None
                l.official_source = "new_base" if l._p_official is not None else "legacy"
                l.official_reason = None if l._p_official is not None else f"not_m3:{l.live_formula}"
            picks[name]["fixed_new_scenario"] = selected()
            # The alias arm shares leg objects with fixed_clean.
            for l, state in zip(legs, saved):
                l._p_official, l.official_source, l.official_reason = state
    for field in ("sgm", "before_filter"):
        if picks["buffer_only"][field] != picks["fixed_proxy"][field]:
            raise ValueError("buffer diagnostic changed upstream selection")
    return {
        "date": g["date"],
        "game_id": g["game_id"],
        "tag": g["tag"],
        "decision": g["decision"],
        "input_sha256": g["input_sha256"],
        "final_at": g["final_at"],
        "snapshot": g["snapshot"],
        "minutes": minute_rows,
        "legs": line_rows,
        "picks": picks,
    }


def main():
    all_games = list(read_games())
    tails = frozen_tails(all_games)
    history = []
    with C.output("paired.jsonl") as out, C.output("fits.jsonl") as fits:
        for day, batch in groupby(all_games, key=lambda g: g["date"]):
            games = list(batch)
            cutoff = min(at(g["decision"]) for g in games)
            past = training(history, day, cutoff)
            fitted = {}
            if len({g["date"] for g in past}) >= WARM:
                rows = [
                    training_row(r, g["return_confirmations"][r["team"]], cutoff)
                    for g in past
                    for r in g["players"].values()
                    if r["y"] is not None
                ]
                for arm in ARMS:
                    fitted[arm], rank = fit(rows, arm)
                    fits.write(
                        json.dumps(
                            {
                                "day": day,
                                "arm": arm,
                                "n": len(rows),
                                "rank": rank,
                                "coef": fitted[arm],
                                "train_dates": sorted({g["date"] for g in past}),
                                "latest_label": max(at(g["final_at"]) for g in past).isoformat(),
                            }
                        )
                        + "\n"
                    )
            for g in games:
                out.write(
                    json.dumps(replay_game(g, fitted, tails), allow_nan=False, separators=(",", ":")) + "\n"
                )
            history.extend(games)
            print(day, len(games), "completed", flush=True)


if __name__ == "__main__":
    main()
