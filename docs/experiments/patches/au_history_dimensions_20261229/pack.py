"""Local upload preflight. Publish a directory only after every part passes the real AU guard."""

import argparse
from bisect import bisect_right
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

import pandas as pd

from history import END, HERE, ROOT
from remote import MODEL_COLUMNS, FEATURES, GROUPS, KEY, START, validate

sys.path.insert(0, str(ROOT / ".agents/scripts"))
sys.path.insert(0, str(HERE.parent / "racing_blend_refit_20261228"))
import colab_queue
from pack_au import split_csv_under_limit


POWER_BASE = "580c8564e9f7529de5e87afb35562c95edd3863b1faffa4db7a10ad00f8af93b"


def precheck(base, panel=None, cache=None, on_dimension=None):
    from power_precheck import run_au
    from ledger_io import atomic_write_text
    import au_logloss_ruler

    if hashlib.sha256(base.read_bytes()).hexdigest() != POWER_BASE:
        raise ValueError("wrong pre-registered pure-engine development baseline")

    def simulate(coverage):
        if cache is None:
            return run_au(base, 0.02, coverage, 5, 50)
        # Fixed numerical inputs and official simulator/ruler. Never cache candidate results here.
        engine = hashlib.sha256(
            Path(run_au.__code__.co_filename).read_bytes() + Path(au_logloss_ruler.__file__).read_bytes()
        ).hexdigest()
        path = cache / f"{POWER_BASE}-{engine}-{coverage.hex()}.json"
        if path.exists():
            result = json.loads(path.read_text())
            seed_rate(result["runs"])
            return result
        result = run_au(base, 0.02, coverage, 5, 50)
        atomic_write_text(path, json.dumps(result, allow_nan=False))
        return result

    res = simulate(0.5)
    receipt = dict(
        res,
        platform="au",
        gap_pp=2,
        coverage=0.5,
        nnull=50,
        baseline_sha256=POWER_BASE,
        pass_rate=sum(r["verdict"] == "PASS" for r in res["runs"]) / 5,
    )

    if receipt["pass_rate"] < 0.5 or panel is None:
        return receipt
    data = pd.read_csv(panel)
    validate(data)
    races = json.loads(base.read_text())["races"]
    keys = [(f"{r['date']}|{r['meeting']}|{r['race']}", h["n"]) for r in races for h in r["rows"]]
    population = pd.DataFrame(keys, columns=KEY).merge(data, on=KEY, validate="one_to_one")
    if len(population) != len(keys):
        raise ValueError("incomplete baseline feature coverage")
    eligible_rows = upload_rows(data)
    historical = eligible_rows[eligible_rows.date < START]
    receipt["panel_sha256"] = panel_digest(panel)
    receipt["by_dimension"] = {}
    for dim in sorted(GROUPS, key=lambda d: d != "joint"):
        cols = GROUPS[dim]
        available = int(population[list(cols)].notna().any(axis=1).sum())
        old = int(historical[list(cols)].notna().any(axis=1).sum())
        coverage = 0.5 * available / len(population)
        runs = simulate(coverage)["runs"] if old and available else []
        receipt["by_dimension"][dim] = dict(
            available=available, total=len(population), historical=old, coverage=coverage, runs=runs
        )
        print(
            f"{dim}: {old} historical, {available}/{len(population)} available, "
            f"{sum(r['verdict'] == 'PASS' for r in runs)}/{len(runs)} PASS",
            file=sys.stderr,
            flush=True,
        )
        if on_dimension is not None:
            on_dimension(receipt, dim, eligible_rows)
    return receipt


def panel_digest(panel):
    import gzip

    with (gzip.open if panel.suffix == ".gz" else open)(panel, "rb") as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1048576), b""):
            digest.update(block)
    return digest.hexdigest()


def seed_rate(runs):
    if [r.get("seed") for r in runs] != list(range(5)) or not all(r.get("verdict") in ("PASS", "REJECT") for r in runs):
        raise ValueError("invalid power runs")
    return sum(r["verdict"] == "PASS" for r in runs) / len(runs)


def power_rate(receipt):
    if receipt.get("baseline_sha256") != POWER_BASE or receipt.get("nnull") != 50:
        raise ValueError("wrong baseline or null count")
    if (receipt.get("platform"), receipt.get("gap_pp"), receipt.get("coverage")) != ("au", 2, 0.5):
        raise ValueError("wrong power experiment")
    rate = seed_rate(receipt["runs"])
    if rate != receipt["pass_rate"]:
        raise ValueError("power summary disagrees with seeds")
    return rate


def opened_dimensions(receipt, *, progress=False):
    if power_rate(receipt) < 0.5:
        return []
    arms = receipt.get("by_dimension") or {}
    if set(arms) - set(GROUPS) or (not progress and set(arms) != set(GROUPS)):
        raise ValueError("missing dimension power checks")
    opened = []
    for dim, item in arms.items():
        n, total, old = item["available"], item["total"], item["historical"]
        if total <= 0 or not 0 <= n <= total or old < 0 or item["coverage"] != 0.5 * n / total:
            raise ValueError("invalid dimension coverage")
        if old and n:
            if seed_rate(item["runs"]) >= 0.5:
                opened.append(dim)
        elif item["runs"]:
            raise ValueError("power reported for unavailable arm")
    # Compute the registered combined arm first. Holm is applied only to the complete family.
    return sorted(opened, key=lambda d: d != "joint")


def upload_rows(panel):
    validate(panel)
    target_days = sorted(panel.loc[panel.date >= START, "date"].unique())
    if not target_days:
        raise ValueError("no development targets")

    def used_at_least_once(row):
        next_day = bisect_right(target_days, row.label_from)
        return next_day < len(target_days) and (pd.isna(row.label_until) or target_days[next_day] <= row.label_until)

    old = panel[
        (panel.date < START)
        & panel.finish_pos.notna()
        & panel[[c for c in FEATURES if c in MODEL_COLUMNS]].notna().any(axis=1)
    ]
    keep = [r.Index for r in old.itertuples() if used_at_least_once(r)]
    return panel[(panel.date >= START) | panel.index.isin(keep)].copy()


def describe_scope(frame, old_rows):
    extra = [c for c in MODEL_COLUMNS if not re.fullmatch(colab_queue.DOMAIN_COLUMNS["au"][1], c)]
    dates = frame.loc[frame.date < START, "date"]
    return dict(
        domain="au",
        requires_separate_approval=extra,
        proposed_rows=len(frame),
        early_dates=[dates.min(), dates.max()] if len(dates) else [],
        early_rows=len(dates),
        local_historical_rows=int(old_rows),
        dev_end=END,
        other_sport_identity_rows=int(frame.race_id.str.contains(colab_queue.OTHER_SPORT).sum()),
    )


def policy_report(panel):
    return describe_scope(upload_rows(panel), (panel.date < START).sum())


def bundled_runner(dimension, paths, output):
    source, marker, _ = (HERE / "remote.py").read_text().partition("# STANDALONE_ENTRYPOINT")
    if not marker or dimension not in GROUPS or not paths:
        raise ValueError("invalid remote entrypoint")
    return (
        source
        + "\nif __name__ == '__main__':\n"
        + f"    table = pd.concat([pd.read_csv(p) for p in {paths!r}], ignore_index=True)\n"
        + f"    predict(table, {dimension!r}).to_csv({output!r}, index=False)\n"
    )


def prepare(panel_path, out, receipt):
    if power_rate(receipt) < 0.5:
        raise ValueError("功效 <50%，唔開臂")
    opened = opened_dimensions(receipt)
    if not opened:
        raise ValueError("no dimension passed its coverage and power gate")
    if receipt.get("panel_sha256") != panel_digest(panel_path):
        raise ValueError("power receipt belongs to a different panel")
    panel = pd.read_csv(panel_path)
    frame = upload_rows(panel)
    scope = describe_scope(frame, (panel.date < START).sum())
    if out.exists():
        raise FileExistsError(out)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "pack"
        stage.mkdir()
        parts = split_csv_under_limit(frame[list(MODEL_COLUMNS)], stage, "history")
        colab_queue.apply_domain(
            colab_queue.with_defaults(dict(domain="au", holdout_after=END, input=list(map(str, parts))))
        )
        # Only the reviewed date/column policy in colab_queue can unlock the real inputs.
        for d in opened:
            script = stage / f"{d}.py"
            paths = ["/content/" + p.name for p in parts]
            script.write_text(bundled_runner(d, paths, f"/content/{d}.csv"))
            job = dict(
                domain="au",
                gpu="none",
                holdout_after=END,
                timeout=5400,
                script=str((out / script.name).resolve()),
                input=[str((out / p.name).resolve()) for p in parts],
                output=[f"/content/{d}.csv"],
            )
            (stage / f"{d}.json").write_text(json.dumps(job, indent=2) + "\n")
        manifest = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in parts}
        (stage / "manifest.json").write_text(json.dumps(dict(policy=scope, inputs=manifest), indent=2) + "\n")
        stage.rename(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("panel", type=Path)
    ap.add_argument("--inspect", action="store_true")
    ap.add_argument("--power", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if args.inspect:
        print(json.dumps(policy_report(pd.read_csv(args.panel)), indent=2))
    elif args.power and args.out:
        prepare(args.panel, args.out, json.loads(args.power.read_text()))
    else:
        ap.error("choose --inspect or both --power and --out")
