"""Read the successful attempt and sealed local design. pack.py embeds shared functions for colab_followup."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
import hashlib
import json
import math
from operator import mul
from pathlib import Path
import random
import re
import sys
import unicodedata

import numpy as np

# BEGIN shared functions
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_tipmoney_20270101.market import (
    STAT,
    us_day,
    availability_name_key,
    canonical_game_tag,
    devig_two_way_proportional,
)
from nba_engine.new_base import tail
from nba_absence_share_20261231.judge import weights, boot, holm, ll1, file_sha
# END shared functions

EXP = "EXP-20270101-02"
YMAX = {"PTS": 90, "REB": 40, "AST": 32, "FG3M": 18}


def load_predictions(attempt, manifest):
    s = json.loads((attempt / "summary.json").read_text())
    path = attempt / "pred.npz"
    if (
        s["exp"] != EXP
        or manifest["exp"] != EXP
        or s["smoke"] is not False
        or manifest["smoke"] is not False
        or s["files"] != manifest["files"]
        or s["model"] != manifest["model"]
        or s["xgboost"] != "3.4.1"
        or s["runner_sha"] != manifest["runner_sha"]
        or file_sha(path) != s["sha256"]
    ):
        raise ValueError("attempt does not match formal sealed job")
    with np.load(path, allow_pickle=False) as pred:
        columns = {f"{a}_{s}" for a in ("A5", "AS", "L10") for s in YMAX}
        if set(pred.files) != columns | {"date", "game_id", "player_id"}:
            raise ValueError("unexpected distribution file columns")
        fields = [pred[k] for k in ("date", "game_id", "player_id")]
        if any(x.shape != (len(manifest["keys"]),) for x in fields) or any(
            x.dtype.kind not in "iu" for x in fields[1:]
        ):
            raise ValueError("prediction identity shape or type mismatch")
        ids = list(zip(*(x.tolist() for x in fields)))
        if len(ids) != s["rows"] or ids != list(map(tuple, manifest["keys"])) or len(set(ids)) != len(ids):
            raise ValueError("missing, reordered or duplicate prediction keys")
        for day, _, _ in ids:
            if us_day((date.fromisoformat(day) + timedelta(days=1)).isoformat()) != day:
                raise ValueError("invalid prediction date")
        arrays = {}
        for k in columns:
            p = pred[k]
            if (
                p.shape != (len(ids), YMAX[k.split("_")[1]] + 1)
                or not np.isfinite(p).all()
                or p.min() < 0
                or p.max() > 1
                or np.max(np.abs(p.sum(1) - 1)) > 2e-5
            ):
                raise ValueError("damaged distribution")
            arrays[k] = p
    return {key: i for i, key in enumerate(ids)}, arrays


def settlement_value(r):
    if r["outcome"] == "void":
        return None
    if r["outcome"] not in ("hit", "miss") or isinstance(r["actual"], bool):
        raise ValueError("invalid settlement")
    v = float(r["actual"])
    if not math.isfinite(v) or v < 0 or v != int(v):
        raise ValueError("invalid settlement stat")
    return int(v)


def allowed_ledger_days(folder):
    days = set()
    for p in folder.glob("2026-*.jsonl"):
        d = p.stem
        if date.fromisoformat(d).isoformat() != d:
            raise ValueError("invalid ledger filename")
        try:
            us_day(d)
        except ValueError:
            continue
        days.add(d)
    return days


def verify_unmatched(unmatched, settled):
    for key in unmatched:
        if settled.get(key) is not None:
            raise ValueError(f"unmatched player with a nonvoid settlement: {key}")


def settlements(ledger, lines, unmatched=()):
    wanted = {(r["day"], r["game"], r["name"], r["stat"]) for r in lines}
    wanted.update(unmatched)
    result = {}
    if {k[0] for k in wanted} - set(ledger):
        raise ValueError("missing sealed ledger day")
    for d, item in sorted(ledger.items()):
        us_day(d)  # Before opening or hashing the ledger.
        path = Path(item["path"])
        if path.name != d + ".jsonl" or file_sha(path) != item["sha"]:
            raise ValueError("source ledger changed")
        if not any(k[0] == d for k in wanted):
            continue
        with path.open("rb") as f:
            for text in f:
                if b'"settlement"' not in text:
                    continue
                r = json.loads(text)
                if r.get("row_type") != "settlement":
                    continue
                if r["target_date"] != d:
                    raise ValueError("settlement day mismatch")
                k = (
                    d,
                    canonical_game_tag(r["game_tag"]),
                    availability_name_key(r["player"]),
                    STAT.get(r["market"]),
                )
                if k not in wanted:
                    continue
                v = settlement_value(r)
                # Hit/miss differ across lines, but a player's stat and void status cannot.
                if result.setdefault(k, v) != v:
                    raise ValueError("contradictory ledger settlements")
        if file_sha(path) != item["sha"]:
            raise ValueError("source changed during settlement")
    return result


def settled_rows(lines, boxes, settled, ids, predictions):
    out, counts, seen = [], Counter(), set()
    for r in lines:
        if us_day(r["day"]) != r["us"]:
            raise ValueError("US and Sydney dates disagree")
        k = (r["us"], r["game_id"], r["player_id"])
        lk = (*k, r["stat"], r["line"])
        if lk in seen or k not in ids or k[1:] not in boxes:
            raise ValueError("missing or duplicate player/line in sealed panel")
        seen.add(lk)
        key = (r["day"], r["game"], r["name"], r["stat"])
        y = boxes[k[1:]][r["stat"]]
        if key in settled:
            if settled[key] is None:
                counts["void"] += 1
                continue
            counts["ledger_box_difference"] += int(y != settled[key])
            counts["ledger"] += 1
            y = settled[key]
        else:
            counts["box_only"] += 1
        threshold = math.ceil(r["line"])
        if r["line"] % 1 != 0.5 or not 1 <= threshold <= YMAX[r["stat"]]:
            raise ValueError("invalid line")
        probs = {a: tail(predictions[a + "_" + r["stat"]][ids[k]], threshold) for a in ("A5", "AS", "L10")}
        out.append(
            dict(r, **probs, market=devig_two_way_proportional(r["over"], r["under"]), y=int(y >= threshold))
        )
    return out, dict(counts)


def compare_prices(lines):
    out = {}
    for subset in ("all", "new_out"):
        group = [r for r in lines if subset == "all" or r["new_out"]]
        for key in ("before", "snapshot21"):
            matched = [r for r in group if r[key] is not None]
            deltas = [
                devig_two_way_proportional(r["over"], r["under"]) - devig_two_way_proportional(*r[key][1:])
                for r in matched
            ]
            n = len(matched)
            out[subset + "/" + key] = dict(
                n=n,
                missing=len(group) - n,
                mean_over_before=sum(r[key][1] for r in matched) / n if n else None,
                mean_under_before=sum(r[key][2] for r in matched) / n if n else None,
                mean_over_after=sum(r["over"] for r in matched) / n if n else None,
                mean_under_after=sum(r["under"] for r in matched) / n if n else None,
                mean_q_change_pp=100 * sum(deltas) / n if n else None,
                mean_abs_q_change_pp=100 * sum(map(abs, deltas)) / n if n else None,
                over_up=sum(x > 0 for x in deltas),
                over_down=sum(x < 0 for x in deltas),
            )
    return out


def metrics(rows, opened):
    days = sorted({r["day"] for r in rows})
    if len(days) < 2 or not opened or not set(opened) <= {"L", "market"}:
        raise ValueError("insufficient days or invalid power gate")
    draws = weights(days)

    def summary(pairs):
        by = defaultdict(float)
        n = Counter()
        for d, v in pairs:
            by[d] += v
            n[d] += 1
        count = sum(n.values())
        if len(n) < 2:
            return dict(
                n=count, days=len(n), d=sum(by.values()) / count if count else None, lo=None, hi=None, p=None
            )
        return dict(boot([by[d] for d in days], [n[d] for d in days], draws), days=len(n))

    def loss(group, a, b):
        return summary((r["day"], ll1(r[a], r["y"]) - ll1(r[b], r["y"])) for r in group)

    primary = {k: loss(rows, "A5", k) for k in opened}
    adjusted = holm({k: primary[k]["p"] if k in opened else 1.0 for k in ("L", "market")})
    for k, v in primary.items():
        v["holm"] = adjusted[k]
        v["decision"] = "明顯變差" if v["lo"] > 0 else "過關" if v["hi"] < 0 and v["holm"] < 0.05 else "分唔到"
    sub = [r for r in rows if r["new_out"]]
    roi = {}
    for a in ("A5", "L"):
        for limit in (0.05, 0.03):
            for subset, group in [("all", rows), ("new_out", sub)]:
                for side in ("over", "under"):
                    pairs = []
                    for r in group:
                        edge = r[a] - r["market"]
                        if (edge if side == "over" else -edge) + 1e-12 < limit:
                            continue
                        hit = r["y"] if side == "over" else 1 - r["y"]
                        pairs.append((r["day"], hit * r[side] - 1))
                    v = summary(pairs)
                    roi[f"{a}/{limit}/{subset}/{side}"] = {k: v[k] for k in ("n", "days", "d", "lo", "hi")}
    return dict(
        lines=len(rows),
        days=len(days),
        primary=primary,
        not_open=sorted({"L", "market"} - set(opened)),
        upper_bound_AS_vs_L=loss(rows, "AS", "L"),
        matched_decade_A5_vs_L10=loss(rows, "A5", "L10") if "L" in opened else None,
        new_out_A5_vs_L=loss(sub, "A5", "L") if "L" in opened else None,
        roi=roi,
    )


def run(attempt, path, sha):
    if file_sha(path) != sha:
        raise ValueError("wrong local manifest")
    manifest = json.loads(path.read_text())
    design = Path(manifest["design"])
    if file_sha(design) != manifest["design_sha"]:
        raise ValueError("power or local inventory changed")
    d = json.loads(design.read_text())
    if d["exp"] != EXP or not d["power"]["opened"]:
        raise ValueError("wrong or unopened design")
    ids, pmfs = load_predictions(attempt, manifest)
    local_lines = design.with_name("lines.json")
    box = Path(d["panel"]) / "box.csv"
    if file_sha(local_lines) != d["lines_sha"] or file_sha(box) != d["files"]["box.csv"]:
        raise ValueError("local labels or quote lock changed")
    lines = json.loads(local_lines.read_text())
    if len(lines) != d["inventory"]["selected"]:
        raise ValueError("incomplete line lock")
    boxes = {}
    with box.open() as f:
        for r in csv.DictReader(f):
            k = int(r["game_id"]), int(r["player_id"])
            if k in boxes:
                raise ValueError("duplicate box")
            boxes[k] = {s: int(r[s]) for s in YMAX}
    if set(boxes) != {k[1:] for k in ids}:
        raise ValueError("sealed boxes and predictions disagree")
    if set(d["ledger"]) != allowed_ledger_days(Path(d["ledger_dir"])):
        raise ValueError("sealed ledger file set changed")
    unmatched = list(map(tuple, d["unmatched"]))
    actuals = settlements(d["ledger"], lines, unmatched)
    verify_unmatched(unmatched, actuals)
    rows, audit = settled_rows(lines, boxes, actuals, ids, pmfs)
    report = metrics(rows, d["power"]["opened"])
    report.update(inventory=d["inventory"], settlement=audit, price_change=compare_prices(lines))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False))
    decisions = {k: v["decision"] for k, v in report["primary"].items()}
    print(f"同一批 {len(rows)} 條已結算線、{report['days']} 日。")
    for k, v in report["primary"].items():
        print(
            f"A5 對 {k} 過盤 log-loss 差 {v['d']:+.5f} [{v['lo']:+.5f}, {v['hi']:+.5f}]，Holm p {v['holm']:.4f}。"
        )
    for k in report["not_open"]:
        print(f"A5 對 {k} 功效不足，保留家族位置，冇開主判。")
    headline = (
        "REJECT（明顯變差）"
        if "明顯變差" in decisions.values()
        else "值得再驗"
        if "過關" in decisions.values()
        else "樣本分唔到"
    )
    print("判決：" + headline + "；" + str(decisions) + "。AS 只係資訊上限，盈利只作描述。")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("attempt", type=Path)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("sha")
    args = ap.parse_args()
    run(args.attempt, args.manifest, args.sha)
