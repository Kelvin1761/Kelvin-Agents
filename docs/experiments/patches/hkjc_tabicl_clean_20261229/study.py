"""Read sealed dev tables, prepare blind folds and evaluate paired F2 predictions locally."""

import argparse
import json
import tempfile
from collections import defaultdict
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from assemble import KEY, verified
from rebuild import FROZEN, HERE, OUT, REPO, SCRATCH, TRAIN, WXNR_EXCLUDED, dev, digest, publish_dir

sys.path[:0] = [
    str(HERE.parent / "hkjc_tabicl_20261222"),
    str(REPO / ".agents/skills/shared_racing/scripts"),
]
from run_tabicl import SEASONS, prob
from hkjc_tabicl_freeze import fit, nll
from hkjc_racing_engine.model_blend import deltas
import hkjc_replay_compare_v5 as v52
import market_ruler

ARMS = ("baseline", "history", "card", "labels", "market", "gap_market", "engine_pit_control", "clean")
SEALED_VIEWS = "a2b17ec360cfd0afc947222ec751005994b5cec07b66ee2c6164fda21c586396"


def registered():
    path = OUT / "tables"
    return json.loads((path / "manifest.json").read_text())


def engine_accepted(stamp, here):
    """Context engine is today's: same stamp, same packing tree, or a check_engine.py receipt for that tree."""
    if stamp["engine"] == here:
        return True
    proof = stamp.get("engine_proof")
    if not proof:
        return False
    if proof["local"] == here:
        return True
    path = OUT / "engine-equivalence" / f"{here}.json"
    if not path.is_file():
        return False
    receipt = json.loads(path.read_text())
    return (
        receipt.get("packed_local") == proof["local"]
        and receipt.get("packed_colab", proof["colab"]) == proof["colab"]
        and receipt.get("engine") == here
        and receipt.get("sampled_races", 0) >= 24
        and receipt.get("sampled_races") == len(receipt.get("races", []))
        and receipt.get("differences") == 0
    )


def excluded_race_ids(keys):
    return set(keys.loc[[ (d, int(n)) in WXNR_EXCLUDED for d, n in zip(keys.date, keys.number) ], "race"])


def exclusions():
    keys = verified(OUT / "tables/runner_keys.csv.gz", registered())
    ids = excluded_race_ids(keys)
    if len(ids) != len(WXNR_EXCLUDED):
        raise ValueError("missing or ambiguous excluded WXNR races")
    return ids


def source(arm, *, diagnostic_include_excluded=False):
    if arm not in ARMS:
        raise ValueError("unregistered arm")
    if diagnostic_include_excluded and arm != "baseline":
        raise ValueError("excluded races are only available for baseline diagnostics")
    config = json.loads(FROZEN.read_text())
    if arm == "baseline":
        frames = []
        for name, sha in sorted(config["training_sha256"].items()):
            path = TRAIN / name
            if digest(path) != sha:
                raise ValueError("wrong frozen context")
            frames.append(pd.read_csv(path))
        df = pd.concat(frames, ignore_index=True)
    elif arm in ("engine_pit_control", "clean"):
        folder = OUT / arm
        from engine_fingerprint import local
        from rebuild import CLEAN_VERSION

        stamp = json.loads((folder / "manifest.json").read_text())
        if not engine_accepted(stamp, local()) or stamp["feature_version"] != CLEAN_VERSION:
            raise ValueError("engine context no longer matches local replay and prerace code")
        df = verified(folder / "features.csv.gz", stamp)
    else:
        df = verified(OUT / "tables" / (arm + ".csv.gz"), registered())
    if (
        list(df.columns) != config["training_columns"]
        or df[KEY].isna().any().any()
        or df.duplicated(KEY).any()
    ):
        raise ValueError("duplicate/missing identity or wrong F2 schema")
    if (
        not np.isfinite(df[["raw", "pos"]]).all().all()
        or not df.pos.between(1, 99).all()
        or not (df.pos % 1 == 0).all()
    ):
        raise ValueError("invalid F2 label or engine score")
    for day in df.date.unique():
        dev(day)
    return df.copy() if diagnostic_include_excluded else df.loc[~df.race.isin(exclusions())].copy()


def fold(df, lo, hi):
    days = sorted(df.loc[df.date < lo, "date"].unique())
    if len(days) < 4 or not df.date.between(lo, hi).any():
        raise ValueError("incomplete season")
    cut = days[int(0.7 * len(days))]
    frame = df.loc[df.date <= hi].copy()
    label = frame.loc[frame.date >= cut, [*KEY, "pos", "raw"]].copy()
    label["part"] = np.where(label.date < lo, "oof", "test")
    label["season"] = int(lo[:4])
    frame.loc[frame.date >= lo, "pos"] = np.nan
    return frame, label, cut


def approved_views_columns():
    approved = SCRATCH / "hkjc-views-20261229-pack/manifest.json"
    if digest(approved) != SEALED_VIEWS:
        raise ValueError("unrecognized D26 column manifest")
    return json.loads(approved.read_text())["columns"]


def pack(arm):
    """Local handoff only. D26 binds the previous shard hashes, not just the names."""
    df = source(arm)
    columns = approved_views_columns()
    from importlib.util import spec_from_file_location, module_from_spec

    spec = spec_from_file_location("blend_pack_au", HERE.parent / "racing_blend_refit_20261228/pack_au.py")
    splitter = module_from_spec(spec)
    spec.loader.exec_module(splitter)
    dest = OUT / ("views-local-wxnr-excluded-" + arm)
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        staged = Path(temp) / "views"
        staged.mkdir()
        files = {}
        for lo, hi in SEASONS:
            data, _, cut = fold(df, lo, hi)
            data = data[columns].copy()
            # EXP-03's registered convention excludes unknown numeric placings
            # from training; the full F2 study keeps valid non-finishers negative.
            data.loc[data.pos == 99, "pos"] = np.nan
            fold_dir = staged / lo[:4]
            fold_dir.mkdir()
            data = data.sort_values(KEY)
            if data.loc[data.date >= lo, "pos"].notna().any():
                raise ValueError("test labels must be blind")
            for col in data.select_dtypes(include="number"):
                data[col] = data[col].map(lambda x: "%.7g" % x if pd.notna(x) else "")
            shards = splitter.split_csv_under_limit(data, fold_dir, "dev")
            if len(shards) + 1 > 20:
                raise ValueError("too many fold members")
            for shard in shards:
                files[f"{lo[:4]}/{shard.name}"] = dict(sha256=digest(shard), cut=cut, until=hi)
        info = dict(
            arm=arm,
            files=files,
            columns=columns,
            additional_F2_columns=sorted(set(df) - set(columns)),
            full_engine_replay_verified=arm == "clean",
            local_source_sha256=context_digest(df),
            unverified_for_final_views=[]
            if arm == "clean"
            else [c for c in columns if c == "debut" or c.startswith(("f_", "m_"))],
            upload_authorized=False,
            old_D26_manifest=SEALED_VIEWS,
            reason="new shard hashes and experiment; D26 sealed the original EXP-03 packs",
        )
        (staged / "manifest.json").write_text(json.dumps(info, indent=2, sort_keys=True))
        publish_dir(staged, dest)
    return info


def handoff():
    """The full verified card/history projection can be consumed before engine replay completes."""
    df = source("labels")
    cols = [c for c in df if c in (*KEY, "pos") or c.startswith("x_")]
    dest = OUT / "hkdrift-wxnr-excluded"
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "hkdrift"
        stage.mkdir()
        path = stage / "clean_card_history.csv.gz"
        df[cols].to_csv(path, index=False, compression={"method": "gzip", "mtime": 0})
        info = dict(
            rows=len(df),
            races=df.race.nunique(),
            columns=cols,
            source=registered()["sha256"]["labels.csv.gz"],
            sha256=digest(path),
            engine_columns_included=False,
            upload_authorized=False,
        )
        (stage / "manifest.json").write_text(json.dumps(info, sort_keys=True, indent=2))
        publish_dir(stage, dest)
    allowed = approved_views_columns()
    certified = [c for c in allowed if c in cols]
    pending = [c for c in allowed if c not in cols]
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "exp03"
        stage.mkdir()
        view = stage / "certified_inputs.csv.gz"
        df[certified].to_csv(view, index=False, compression={"method": "gzip", "mtime": 0})
        evidence = dict(rows=len(df), races=df.race.nunique(), columns=certified, pending_engine_columns=pending,
                        date_min=df.date.min(), date_max=df.date.max(), sha256=digest(view),
                        parent_sha256=info["sha256"], upload_authorized=False,
                        labels="local reference, apply the EXP-03 fold masks before export")
        (stage / "manifest.json").write_text(json.dumps(evidence, sort_keys=True, indent=2))
        publish_dir(stage, OUT / "exp03-wxnr-excluded")
    return info


def predict(arm, out):
    """Run the fixed recipe only where the exact dependency and weights are available."""
    from importlib.metadata import version

    if version("tabicl") != "2.2.1":
        raise ValueError("requires tabicl==2.2.1")
    from tabicl import TabICLClassifier
    from hkjc_tabicl_cloud import feats

    df = source(arm)
    all_folds = []
    for lo, hi in SEASONS:
        frame, _, cut = fold(df, lo, hi)
        x = feats(frame)
        for name, tr, te in [
            ("oof", frame.date < cut, frame.date.between(cut, lo, inclusive="left")),
            ("test", frame.date < lo, frame.date >= lo),
        ]:
            model = TabICLClassifier(random_state=0, n_estimators=2)
            model.fit(x[tr], (frame.loc[tr, "pos"] <= 3).astype(int).to_numpy())
            pred = frame.loc[te, KEY].copy()
            pred["p"] = prob(model, x[te])
            if not pred.p.between(0, 1).all():
                raise ValueError("invalid model probabilities")
            all_folds.append(pred.assign(part=name, season=int(lo[:4]), arm=arm))
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "predictions"
        stage.mkdir()
        path = stage / "pred.csv"
        pd.concat(all_folds).to_csv(path, index=False)
        meta = dict(
            arm=arm,
            tabicl="2.2.1",
            random_state=0,
            n_estimators=2,
            pred_sha256=digest(path),
            context_sha256=context_digest(df),
        )
        (stage / "manifest.json").write_text(json.dumps(meta, sort_keys=True))
        publish_dir(stage, out)


def context_digest(frame):
    import hashlib

    return hashlib.sha256(frame.to_csv(index=False).encode()).hexdigest()


def inputs(arm, path):
    f = source(arm)
    pred = pd.read_csv(path)
    pred = pred.loc[~pred.race.isin(exclusions())].copy()
    config = json.loads(FROZEN.read_text())
    signed = arm == "baseline" and digest(path) == config["fit_source_sha256"]
    if signed:
        raise ValueError("frozen baseline was trained before WXNR race exclusions; retrain baseline")
    else:
        stamp = json.loads(path.with_name("manifest.json").read_text())
        if stamp != dict(
            arm=arm,
            tabicl="2.2.1",
            random_state=0,
            n_estimators=2,
            pred_sha256=digest(path),
            context_sha256=context_digest(f),
        ):
            raise ValueError("wrong model, arm, predictions or context")
    predkeys = [*KEY, "season", "part"]
    exp = pd.concat([fold(f, lo, hi)[1] for lo, hi in SEASONS], ignore_index=True)
    values = pred[[*predkeys, "p", *(["pos", "raw"] if signed else [])]]
    result = exp.merge(
        values, on=predkeys, how="outer", validate="one_to_one", indicator=True, suffixes=("", "_archived")
    )
    if not result._merge.eq("both").all() or not result.p.between(0, 1).all():
        raise ValueError("partial, ambiguous or nonfinite predictions")
    if signed and (
        not result.pos.eq(result.pos_archived).all()
        or not np.allclose(result.raw, result.raw_archived, rtol=0, atol=1e-9)
    ):
        raise ValueError("signed prediction context or label differs from frozen features")
    keys = verified(OUT / "tables/runner_keys.csv.gz", registered())
    from hkjc_tabicl_features import is_valid_start

    ref = keys[keys.status.map(is_valid_start)].copy()
    if arm in ("clean", "engine_pit_control"):
        dest = OUT / arm
        scores = verified(dest / "blend_raw.csv.gz", json.loads((dest / "manifest.json").read_text()))
    else:
        base = source("baseline")[[*KEY, "raw"]].rename(columns={"raw": "old_raw"})
        # The original blend used draw_SD. Pair via the saved race number and
        # runner identity, independently of changes to F2 raw or roster.
        sd = SCRATCH / "hkjc-surface-credit-20261222/v2/retest3/draw_SD.jsonl"
        if digest(sd) != "6c2600c98494b81a08345fdc433f5fa9c3e6e7d650b5b088e07630b0f4345985":
            raise ValueError("draw_SD source changed")
        old = pd.DataFrame(
            dict(
                date=r["date"],
                meeting=r["meeting"],
                number=r["race"],
                n=h["n"],
                sd_raw=h["raw"],
                original_pos=h["pos"] or 99,
            )
            for r in map(json.loads, sd.open())
            for h in r["horses"]
        )
        scores = keys.merge(old, on=["date", "meeting", "number", "n"], validate="one_to_one")
        scores = scores.merge(base, on=KEY, validate="one_to_one").merge(
            f[[*KEY, "raw", "pos"]], on=KEY, validate="one_to_one"
        )
        if not scores.pos.eq(scores.original_pos).all():
            raise ValueError("draw_SD label mismatch")
        scores["blend_raw"] = scores.sd_raw + scores.raw - scores.old_raw
    result = result.merge(ref, on=KEY, validate="many_to_one").merge(
        scores[[*KEY, "blend_raw"]], on=KEY, validate="many_to_one"
    )
    if len(result) != len(exp.merge(ref[KEY], on=KEY)) or not np.isfinite(result.blend_raw).all():
        raise ValueError("unpaired SD/engine scores")
    result = result.merge(f[[*KEY, "x_awt"]], on=KEY, validate="many_to_one")
    if arm in ("clean", "engine_pit_control"):
        result["engine"] = json.loads((OUT / arm / "manifest.json").read_text())["engine"]
    result["z"] = result.blend_raw / 10
    p = result.p.clip(1e-4, 1 - 1e-4)
    result["lt"] = np.log(p / (1 - p))
    return result


def race_map(df, par):
    races = {}
    from pit_sources import strict_venue_key

    for rid, g in df.groupby("race"):
        if g.n.duplicated().any() or any(
            g[k].nunique() != 1 for k in ("meeting", "date", "number", "x_awt") if k in g
        ):
            raise ValueError("ambiguous race or runner identity")
        ra = g.set_index("n").blend_raw.to_dict()
        adjust = deltas(ra, g.set_index("n").p.to_dict(), par)
        hs = [
            dict(n=r.n, pos=r.pos, raw=ra[r.n] + adjust[r.n], sp=float(r.sp) if np.isfinite(r.sp) else None)
            for r in g.itertuples()
        ]
        races[rid] = dict(
            date=g.date.iloc[0],
            meeting=g.meeting.iloc[0],
            race=int(g.number.iloc[0]) if "number" in g else int(rid),
            venue=strict_venue_key(g.meeting.iloc[0][11:]),
            awt=bool(g.x_awt.iloc[0]) if "x_awt" in g else False,
            engine=g.engine.iloc[0] if "engine" in g else None,
            horses=hs,
            picks=[h["n"] for h in sorted(hs, key=lambda h: (-h["raw"], h["n"]))],
        )
    return races


def calibration(df):
    a, b = fit(df, ["z", "lt"])
    return dict(a=a, b=b, beta0=fit(df, ["z"])[0], clip=1e-4)


def judge(left, right, *, contract_dir=None, fixed_fits=None):
    index = [*KEY, "season", "part"]
    arms = [arm.sort_values(index).reset_index(drop=True) for arm in (left, right)]
    official = [
        *index,
        "pos",
        "status",
        "sp",
        *(k for k in ("meeting", "number", "id", "x_awt") if k in left),
    ]
    if not set(official) <= set(right) or not arms[0][official].equals(arms[1][official]):
        raise ValueError("unpaired official field, price or label")
    boot = defaultdict(lambda: defaultdict(list))
    maps, market, slopes, fits = [{}, {}], [{}, {}], {}, {}
    for lo, _ in SEASONS:
        year = int(lo[:4])
        train = []
        for i, arm in enumerate(arms):
            window = arm[arm.season == year]
            oof, test = (window[window.part == k] for k in ("oof", "test"))
            if oof.empty or test.empty or oof.date.max() >= test.date.min():
                raise ValueError("empty fold or overlapping calibration")
            par = fixed_fits[year] if fixed_fits is not None else calibration(oof)
            fits[(year, i)] = par
            train.append(race_map(oof, par))
            fold_map = race_map(test, par)
            top3 = v52.fit(list(train[i].values()))
            for rid, scored in fold_map.items():
                loss, size = v52.ll(scored, top3)
                boot["blend_top3_nll"][scored["date"]].extend(
                    ((rid, n), i, (1 if i else -1) * loss / size) for n in range(size)
                )
            maps[i].update(fold_map)
            if year == int(SEASONS[0][0][:4]):
                market[i].update(train[i])
            market[i].update(fold_map)
        slopes[year] = tuple(v52.fit_top2(*train, list(train[0]), side) for side in (False, True))
        for i, arm in enumerate(arms):
            test = arm[(arm.season == year) & (arm.part == "test")]
            sign = 1 if i else -1
            losses = nll(test, ["z", "lt"], [fits[year, i]["a"], fits[year, i]["b"]])
            for rid, loss in losses.items():
                boot["win_nll"][maps[i][rid]["date"]].append((rid, i, sign * loss))
            # Evaluate top-three probability of the F2 model as trained.
            lp = np.where(test.pos <= 3, test.p, 1 - test.p).clip(1e-12, 1)
            for r, loss in zip(test.itertuples(), -np.log(lp)):
                boot["F2_top3_nll"][r.date].append(((r.race, r.n), i, sign * loss))
    for rid, b in maps[0].items():
        c = maps[1][rid]
        for i, r in enumerate((b, c)):
            pos = {h["n"]: h["pos"] for h in r["horses"]}
            m = v52.race_metrics(r["picks"], [n for n, p in pos.items() if p <= 3], actual_pos=pos)
            for metric in ("gold", "good_positional"):
                boot[metric + "_pp"][r["date"]].append((rid, i, (1 if i else -1) * 100 * float(m[metric])))
    report = {}
    for metric, days in boot.items():
        paired = {}
        for day, values in days.items():
            blocks = [{k: v for k, s, v in values if s == i} for i in (0, 1)]
            if blocks[0].keys() != blocks[1].keys():
                raise ValueError("incomplete daily pairs")
            paired[day] = [v + blocks[1][k] for k, v in blocks[0].items()]
        mean, ci = market_ruler.bootstrap_mean(paired, seed=0, n=2000)
        absolute = [
            float(
                np.mean(
                    [
                        abs_value * (1 if side else -1)
                        for values in days.values()
                        for _, i, abs_value in values
                        if i == side
                    ]
                )
            )
            for side in (0, 1)
        ]
        report[metric] = dict(baseline=absolute[0], candidate=absolute[1], delta=mean, ci=ci)
    report["v52"] = v52.evaluate_v52_guardrails(
        *maps,
        keys=list(maps[0]),
        top2_beta=lambda rid: slopes[v52.season(maps[0][rid]["date"])],
        bootstrap=2000,
        seed=0,
    )
    markets, exclusions = [], []
    for series in market:
        data = [
            dict(
                date=r["date"],
                meeting=r["meeting"],
                race=r["race"],
                rows=[dict(n=h["n"], pos=h["pos"], ability=h["raw"], sp=h["sp"]) for h in r["horses"]],
            )
            for r in series.values()
        ]
        prepared, skipped = market_ruler.prepare(data)
        exclusions.append(skipped)
        gaps = market_ruler.gap_to_market(prepared)
        markets.append(
            {r["key"]: v for r, v in zip(prepared, gaps) if r["date"] >= SEASONS[0][0] and v is not None}
        )
    if not markets[0] or markets[0].keys() != markets[1].keys():
        raise ValueError("incomplete paired market sample")
    daily = defaultdict(list)
    for key in markets[0]:
        daily[key[0]].append(markets[1][key] - markets[0][key])
    report["market_gap"] = dict(
        baseline=float(np.mean(list(markets[0].values()))),
        candidate=float(np.mean(list(markets[1].values()))),
        races=len(markets[0]),
        skipped=exclusions,
        delta_ci=market_ruler.bootstrap_mean(daily, seed=0, n=2000),
    )
    report["races"] = len(maps[0])
    report["fold_oof_calibrations"] = {f"{y}-{i}": par for (y, i), par in fits.items()}
    if fixed_fits is None:
        report["refit_all_dev_test_for_future_only"] = [
            calibration(arm[arm.part == "test"]) for arm in arms
        ]
    if contract_dir is not None:
        # Use the repository's full v5.2 evaluator for the shuffle null and verdict.
        # The first season has only the registered OOF tail as probability warm-up.
        import subprocess

        with tempfile.TemporaryDirectory(dir=contract_dir.parent) as temp:
            dest = Path(temp) / "v52"
            dest.mkdir()
            files = []
            for name, series in zip(("baseline", "candidate"), market):
                path = dest / (name + ".jsonl")
                with path.open("w") as f:
                    for race in series.values():
                        f.write(json.dumps(race, ensure_ascii=False, allow_nan=False) + "\n")
                files.append(path)
            command = [sys.executable, v52.__file__, *map(str, files), "--window", "dev", "--null", "200"]
            with (dest / "v52.txt").open("w") as f:
                subprocess.run(command, stdout=f, check=True)
            (dest / "paired.json").write_text(json.dumps(report, indent=2, allow_nan=False))
            publish_dir(dest, contract_dir)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("handoff")
    for cmd in ("pack", "predict"):
        child = sub.add_parser(cmd)
        child.add_argument("arm", choices=ARMS)
        if cmd == "predict":
            child.add_argument("out", type=Path)
    j = sub.add_parser("judge")
    for side in ("left", "right"):
        j.add_argument(side, choices=ARMS)
        j.add_argument(side + "_pred", type=Path)
    j.add_argument(
        "--contract-dir",
        type=Path,
        help="also run the canonical dev v5.2 shuffle null and store both replays",
    )
    args = p.parse_args()
    if args.command == "handoff":
        print(json.dumps(handoff(), indent=2))
    elif args.command == "predict":
        predict(args.arm, args.out)
    elif args.command == "pack":
        print(json.dumps(pack(args.arm), indent=2))
    else:
        print(
            json.dumps(
                judge(
                    inputs(args.left, args.left_pred),
                    inputs(args.right, args.right_pred),
                    contract_dir=args.contract_dir,
                ),
                indent=2,
                allow_nan=False,
            )
        )
