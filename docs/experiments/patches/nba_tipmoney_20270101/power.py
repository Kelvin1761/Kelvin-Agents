"""Seal local candidates and calculate design sensitivity without loading any evaluation outcomes."""

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import NormalDist
import sys
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_tipmoney_20270101 import build as B, market as M
from nba_engine.new_base import tail
from nba_tipmoney_20270101.judge import YMAX
from nba_identity import ROSTER_ALIASES, availability_name_key, verified_roster_name

EXP = "EXP-20270101-02"
EFFECT, CI_HALF = 0.00320, 0.00030
OLD_ROWS, OLD_DAYS = 405916, 1014
FAMILY = ("L", "market")


def sensitivity(lines):
    nov = [r for r in lines if r["day"].startswith("2026-11-")]
    counts = Counter(r["day"] for r in nov)
    n = len(nov)
    if not n:
        raise ValueError("no eligible November lines")
    effective_days = n * n / sum(v * v for v in counts.values())
    z = NormalDist().inv_cdf(0.975)
    # Use the less favourable of row scaling and cluster scaling.
    se_l = CI_HALF / z * max(math.sqrt(OLD_ROWS / n), math.sqrt(OLD_DAYS / effective_days))
    # Extra Bernoulli log-loss contrast L vs q, under the market null. No y needed.
    # Use the same day/row inflation and add standard errors (unknown covariance).
    variance = []
    for r in nov:
        q = M.devig_two_way_proportional(r["over"], r["under"])
        p = min(max(r["L"], 1e-4), 1 - 1e-4)
        slope = math.log(p / (1 - p)) - math.log(q / (1 - q))
        variance.append(q * (1 - q) * slope * slope)
    se_gap = math.sqrt(sum(variance)) / n * max(1, math.sqrt(OLD_DAYS / effective_days * n / OLD_ROWS))
    ses = {"L": se_l, "market": se_l + se_gap}
    power = {k: NormalDist().cdf(EFFECT / s - z) for k, s in ses.items()}
    return dict(
        lines=n,
        days=len(counts),
        effective_days=effective_days,
        se=ses,
        power=power,
        opened=[k for k in FAMILY if power[k] >= 0.50],
    )


def keyed_predictions(z):
    ids = list(zip(z["date"].tolist(), z["game_id"].tolist(), z["player_id"].tolist()))
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate prediction key")
    return {k: i for i, k in enumerate(ids)}


def checked_pmf(p, width):
    if (
        p.shape != (width + 1,)
        or not np.isfinite(p).all()
        or p.min() < 0
        or p.max() > 1
        or abs(float(p.sum()) - 1) > 2e-5
    ):
        raise ValueError("invalid probability distribution")


def join_quotes(rows, index, live):
    by_name = defaultdict(list)
    for r in index:
        by_name[r["us"], r["game"], r["name"]].append(r)
    aliases = {availability_name_key(name): (name, roster, pid) for name, (roster, pid) in ROSTER_ALIASES.items()}
    id_to_i = keyed_predictions(live)
    pmfs = {s: live[s] for s in B.STATS}
    ready, reasons, unmatched = [], Counter(), set()
    for r in rows:
        day, game, name = r["us"], r["game"], r["name"]
        match = by_name[day, game, name]
        if not match and name in aliases:
            provider, roster, pid = aliases[name]
            match = [
                x
                for x in by_name[day, game, availability_name_key(roster)]
                if verified_roster_name(provider, roster, x["player_id"])
            ]
        if len(match) > 1:
            raise ValueError("ambiguous identity on same game and day")
        if not match:
            reasons["unmatched_identity"] += 1
            unmatched.add((r["day"], game, name, r["stat"]))
            continue
        x = match[0]
        if x["reason"] != "ok":
            reasons[x["reason"]] += 1
            continue
        if M._aware(r["tip"]) != M._aware(x["tip"]):
            reasons["inconsistent_tip"] += 1
            continue
        gid, pid = int(x["game_id"]), int(x["player_id"])
        key = (day, gid, pid)
        if key not in id_to_i:
            raise ValueError("eligible player missing sealed live L")
        p = pmfs[r["stat"]][id_to_i[key]]
        checked_pmf(p, YMAX[r["stat"]])
        probability = tail(p, math.ceil(r["line"]))
        if probability is None:
            reasons["outside_model_support"] += 1
            continue
        ready.append(dict(r, game_id=gid, player_id=pid, new_out=x["new_out"] == "True", L=probability))
    keys = [(r["us"], r["game_id"], r["player_id"], r["stat"], r["line"]) for r in ready]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate line after resolving identities")
    return ready, dict(reasons), sorted(unmatched)


def prepare(panel, ledger, live, out):
    if out.exists():
        raise FileExistsError(out)
    receipt = json.loads((panel / "receipt.json").read_text())
    for f, h in receipt["files"].items():
        if M.ref.file_sha(panel / f) != h:
            raise ValueError("panel build hash mismatch")
    if M.ref.file_sha(live) != B.LIVE_SHA:
        raise ValueError("live L is not the frozen production-model prediction")
    quotes, rejected, ledgers = M.inventory(ledger)
    with (panel / "index.csv").open() as f, np.load(live, allow_pickle=False) as predicted:
        ready, missing, unmatched = join_quotes(quotes, csv.DictReader(f), predicted)
    if len(ready) + sum(missing.values()) != len(quotes):
        raise ValueError("inventory denominator mismatch")
    power = sensitivity(ready)
    inventory = dict(
        locked=len(quotes),
        locked_days=len({r["day"] for r in quotes}),
        selected=len(ready),
        days=len({r["day"] for r in ready}),
        reject=rejected,
        missing=missing,
        sub=sum(r["new_out"] for r in ready),
        pre=sum(bool(r["before"]) for r in ready),
        price21=sum(bool(r["snapshot21"]) for r in ready),
        by_day=dict(sorted(Counter(r["day"] for r in ready).items())),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as td:
        stage = Path(td) / "seal"
        stage.mkdir()
        (stage / "lines.json").write_text(json.dumps(ready, sort_keys=True, allow_nan=False))
        spec = dict(
            exp=EXP,
            power=power,
            inventory=inventory,
            ledger=ledgers,
            unmatched=unmatched,
            ledger_dir=str(ledger.resolve()),
            panel=str(panel.resolve()),
            receipt=M.ref.file_sha(panel / "receipt.json"),
            files=receipt["files"],
            lines_sha=M.ref.file_sha(stage / "lines.json"),
        )
        (stage / "design.json").write_text(json.dumps(spec, sort_keys=True))
        stage.rename(out)
    print(json.dumps(dict(power=power, inventory=inventory), ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for k in ("panel", "ledger", "live", "out"):
        ap.add_argument(k, type=Path)
    a = ap.parse_args()
    prepare(a.panel, a.ledger, a.live, a.out)
