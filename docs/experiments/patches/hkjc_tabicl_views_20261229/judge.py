"""Local development screening only. /usr/bin/python3 -S judge.py --help."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import sys

REPO = Path(os.environ.get("WC_REPO_ROOT") or Path(__file__).resolve().parents[4])
sys.path[:0] = [str(REPO / ".agents/skills/shared_wong_choi"), str(REPO / "scratch"),
                str(REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts")]
from au_wet_scale_wf_20261121 import logit as fit_logistic
from day_bootstrap import paired_bootstrap
from hkjc_racing_engine import model_blend

FOLDS = (2021, 2022, 2023)
M = 1
CONTRASTS = {"views": ("pooled", "dual"), "hybrid": ("old_hybrid", "dual_hybrid"),
             "frozen_hybrid": ("old_frozen", "dual_frozen"),
             "absolute_only": ("pooled", "absolute"), "relative_only": ("pooled", "relative")}


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def probability(x):
    p = float(x)
    if not 0 <= p <= 1:
        raise ValueError("invalid probability")
    return p


def check_summary(summary, *, fold, cut, counts, fake, script, pred):
    expected = dict(fold=fold, cut=cut, counts=counts, fake=fake, script=script, pred=pred)
    if any(summary.get(k) != v for k, v in expected.items()) or summary.get("fake") is not fake:
        raise ValueError("checkpoint does not match the registered fold or predictions")


def checked_rows(pack, folders, synthetic):
    manifest = json.loads((pack / "manifest.json").read_text())
    ref_path = pack / "reference.jsonl"
    if (manifest["synthetic"] is not synthetic or (not synthetic and not manifest["cleared"])
            or digest(ref_path) != manifest["reference"] or set(map(int, manifest["folds"])) != set(FOLDS)):
        raise ValueError("pack mode, reference, domain gate or seasons do not match")
    ref = {}
    counts = Counter()
    with ref_path.open(newline="") as stream:
        for row in map(json.loads, stream):
            fold, part, day = int(row["season"]), row["part"], row["date"]
            lo = f"{fold}-09-01"
            hi = min("2024-07-31", f"{fold+1}-08-31")
            cut = manifest["folds"][str(fold)]["cut"]
            if not ("2020-09-01" <= cut < lo and date.fromisoformat(day).isoformat() == day and
                    ((part == "oof" and cut <= day < lo) or (part == "test" and lo <= day <= hi))):
                raise ValueError("reference outside registered OOF/test dates")
            key = fold, part, day, int(row["race"]), int(row["n"])
            if key in ref:
                raise ValueError("duplicate local reference")
            ref[key] = int(row["pos"]), float(row["sd_raw"]), probability(row["p"])
            counts[fold, part] += 1
    seen = set()
    groups = defaultdict(list)
    for folder in folders:
        s = json.loads((folder / "summary.json").read_text())
        fold = s["fold"]
        plan = manifest["folds"][str(fold)]
        pred = folder / "pred.csv"
        if (fold in seen or digest(pack / str(fold) / "run.py") != plan["script"]
                or any(counts[fold, part] != plan["counts"][part] for part in ("oof", "test"))):
            raise ValueError("duplicate or incomplete fold")
        check_summary(s, fold=fold, cut=plan["cut"], counts=plan["counts"], fake=synthetic,
                      script=plan["script"], pred=digest(pred))
        seen.add(fold)
        with pred.open(newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ["date", "race", "n", "part", "pooled", "absolute", "relative"]:
                raise ValueError("unexpected prediction columns")
            for row in reader:
                key = fold, row["part"], row["date"], int(row["race"]), int(row["n"])
                if key not in ref:
                    raise ValueError("unexpected or duplicate prediction")
                pos, raw, old = ref.pop(key)
                pooled, absolute, relative = (probability(row[k]) for k in ("pooled", "absolute", "relative"))
                groups[key[:-1]].append((key[-1], pos, raw, old, pooled, absolute, relative))
    if ref or seen != set(FOLDS):
        raise ValueError("incomplete predictions or missing season")
    return groups


def designs(rows, params):
    # Calculate the official race delta on the whole declared field. Match the ruler's known ranks for loss.
    raw = {n: r for n, _, r, *_ in rows}
    values = {name: {} for name in ("old", "pooled", "absolute", "relative", "dual")}
    for n, _, _, old, pooled, absolute, relative in rows:
        for k, v in zip(values, (old, pooled, absolute, relative, (absolute + relative) / 2)):
            values[k][n] = v
    known = [n for n, pos, *_ in rows if pos != 99]
    field = math.log(3 / (max(4, len(known)) - 3))

    def center(scores):
        avg = sum(scores[n] for n in known) / len(known)
        return {n: scores[n] - avg for n in known}

    engine = center(raw)
    design = {}
    for name, probabilities in values.items():
        p = {n: min(1 - params["clip"], max(params["clip"], x)) for n, x in probabilities.items()}
        logit = center({n: math.log(x / (1 - x)) for n, x in p.items()})
        design[name] = {n: (1., logit[n], field) for n in known}
        if name in ("old", "dual"):
            design[name + "_hybrid"] = {n: (1., logit[n], field, engine[n]) for n in known}
            delta = model_blend.deltas(raw, probabilities, params)
            frozen = center({n: r + delta[n] for n, r in raw.items()})
            design[name + "_frozen"] = {n: (1., frozen[n], field) for n in known}
    return design


def fit_predict(train, test):
    xs, ys = zip(*train)
    # A constant field size is already represented by the intercept.
    cols = [0] + [j for j in range(1, len(xs[0])) if any(x[j] != xs[0][j] for x in xs)]
    w = fit_logistic([[x[j] for j in cols] for x in xs], ys)
    if w is None or not all(map(math.isfinite, w)):
        raise ValueError("OOF calibration did not converge")
    result = []
    for x in test:
        z = sum(b * x[j] for j, b in zip(cols, w))
        p = 1 / (1 + math.exp(-max(-30., min(30., z))))
        result.append(min(1 - 1e-6, max(1e-6, p)))
    return result


def judge(pack, folders, synthetic=False):
    groups = checked_rows(pack, folders, synthetic)
    if digest(model_blend.FROZEN_PATH) != "00ae1fe3a6d32de71eaa1a53f76520a137a517c92b1eb7259f05bfa1f731395a":
        raise ValueError("official blend configuration changed")
    params = model_blend.frozen()
    pairs = defaultdict(list)
    seasons = {}
    for fold in FOLDS:
        train, test = defaultdict(list), defaultdict(list)
        ids = []
        for (season, part, day, race), rows in sorted(groups.items()):
            if season != fold:
                continue
            x = designs(rows, params)
            for n, pos, *_ in sorted(rows):
                if pos == 99:
                    continue
                for name in x:
                    if part == "oof":
                        train[name].append((x[name][n], pos <= 3))
                    else:
                        test[name].append(x[name][n])
                if part == "test":
                    ids.append((day, f"{race}/{n}", pos <= 3))
        losses = {}
        for name in set(k for pair in CONTRASTS.values() for k in pair):
            probs = fit_predict(train[name], test[name])
            losses[name] = [-math.log(p if y else 1-p) for (_, _, y), p in zip(ids, probs)]
        seasons[fold] = {"runners": len(ids), "days": len({d for d, _, _ in ids}),
                         "loss": {name: sum(v)/len(v) for name, v in losses.items()}}
        for comparison, (b, c) in CONTRASTS.items():
            seasons[fold][comparison] = sum(y-x for x, y in zip(losses[b], losses[c])) / len(ids)
            pairs[comparison].extend(dict(id=k, date=d, baseline_loss=x, candidate_loss=y)
                                     for (d, k, _), x, y in zip(ids, losses[b], losses[c]))
    stats = {k: paired_bootstrap(v, seed=7, iterations=2000) for k, v in pairs.items()}
    ci = [stats[k]["ci_95"] for k in ("views", "hybrid")]
    if synthetic:
        verdict = "模擬驗通，未作研究判決"
    elif all(hi < 0 for _, hi in ci):
        verdict = "值得再驗"
    elif any(lo >= 0 for lo, _ in ci):
        verdict = "REJECT"
    else:
        verdict = "樣本分唔到"
    return dict(m=M, synthetic=synthetic, verdict=verdict, comparisons=stats, seasons=seasons)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack", type=Path, required=True)
    ap.add_argument("--results", nargs=3, type=Path, required=True)
    ap.add_argument("--synthetic", action="store_true")
    args = ap.parse_args()
    try:
        res = judge(args.pack, args.results, args.synthetic)
    except (ValueError, KeyError, OSError, TypeError, ArithmeticError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        sys.exit(2)
    print(json.dumps(res, ensure_ascii=False, sort_keys=True, allow_nan=False))
    print("判決：" + res["verdict"])
