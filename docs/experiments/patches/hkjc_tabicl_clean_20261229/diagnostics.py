"""Dev-only diagnostics. Fixed F2 probabilities cannot stand in for retrained predictions."""

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np

from study import KEY, OUT, SEASONS, calibration, digest, inputs, judge, publish_dir, source
from hkjc_tabicl_cloud import feats


def input_changes():
    arms = ("baseline", "history", "card", "labels", "market", "gap_market")
    previous = None
    result = {}
    for arm in arms:
        frame = source(arm)
        index = frame.set_index(KEY).index
        x = feats(frame)
        if previous is not None:
            base_keys, base_x = previous
            ix = base_keys.get_indexer(index)
            if np.any(ix < 0):
                raise ValueError("candidate contains a runner absent from the frozen study")
            left = base_x[ix]
            rows = ~np.all((left == x) | (np.isnan(left) & np.isnan(x)), axis=1)
            result[arm] = dict(
                affected_model_rows=int(rows.sum()),
                affected_races=int(frame.loc[rows, "race"].nunique()),
                removed_runners=len(base_keys) - len(index),
                affected_by_season={
                    str(y): int(count)
                    for y, count in frame.loc[rows, "date"]
                    .map(lambda d: int(d[:4]) - (d[5:7] < "09"))
                    .value_counts()
                    .items()
                },
            )
        previous = index, x
    return result


def profile_parity():
    """Apply the live profile reader to the same archived observations and check every clean F2 lag."""
    import pandas as pd
    import hkjc_history_replay_profile as replay_profiles
    from hkjc_tabicl_paper import profile_runs
    from hkjc_tabicl_features import past
    from rebuild import DATA
    from assemble import verified
    from study import registered

    keys = verified(OUT / "tables/runner_keys.csv.gz", registered())
    rows = source("labels").merge(keys, on=KEY, validate="one_to_one")
    replay_profiles.ARCHIVE = DATA / "horses_dev.jsonl.gz"
    replay_profiles._archive.cache_clear()
    profiles = {}
    mismatches = []
    fields = set()
    for r in rows.itertuples():
        if r.id not in profiles:
            profiles[r.id] = profile_runs(replay_profiles._scraper(r.id), clean=True)
        values = past(profiles[r.id], r.date, "awt" if r.x_awt else "turf", r.x_dist, clean=True)
        for k, live in values.items():
            field = "x_" + k
            fields.add(field)
            old = getattr(r, field)
            if not ((pd.isna(live) and pd.isna(old)) or np.isclose(live, old, rtol=0, atol=1e-10)):
                mismatches.append(dict(race=r.race, n=r.n, field=field, offline=old, live=live))
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "profile-parity"
        stage.mkdir()
        data = pd.DataFrame(mismatches, columns=["race", "n", "field", "offline", "live"])
        data.to_csv(stage / "differences.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
        result = dict(
            rows=len(rows),
            fields=sorted(fields),
            different_cells=len(data),
            different_rows=len(data[["race", "n"]].drop_duplicates()),
            source=digest(replay_profiles.ARCHIVE),
        )
        print(result, flush=True)
        (stage / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True))
        publish_dir(stage, OUT / "profile-parity-wxnr-excluded")
    if mismatches:
        raise ValueError("live vs training profile feature parity failed")


def smoke_diff():
    """Record all raw/matrix/leaf values for the two real acceptance cases and the PIT control."""
    import gzip
    import hashlib
    import pandas as pd
    from assemble import verified
    from engine_fingerprint import local
    from rebuild import DATA, PACK
    from study import registered

    tables = OUT / "tables"
    keys = verified(tables / "runner_keys.csv.gz", registered())
    old = source("baseline", diagnostic_include_excluded=True).merge(keys, on=KEY, validate="one_to_one")
    cols = [c for c in old if c in ("raw", "debut") or c.startswith(("f_", "m_"))]
    with gzip.open(OUT / "dev-cards.jsonl.gz", "rt") as inp:
        cards = {(m, n): hashlib.sha256(text.encode()).hexdigest() for m, n, text in map(json.loads, inp)}
    common = dict(engine=local(), market=digest(OUT / "history/market_complete.json"))
    samples, evidence = [], {}
    for path in sorted((OUT / "smoke" / local()).glob("*.jsonl")):
        record = json.loads(path.read_text())
        original = path.stem.endswith("original-pit")
        pit = DATA / "pit_rows_dev.csv.gz" if original else OUT / "history/pit_rows_dev.csv.gz"
        style = PACK / "HKJC_Sections/run_style.json" if original else OUT / "auxiliary/run_style_complete.json"
        expected = dict(**common, run_style=digest(style), pit=digest(pit), card_sha256=cards[record["meeting"], record["number"]])
        if any(record[k] != v for k, v in expected.items()):
            raise ValueError(f"wrong sample provenance: {path}")
        ref = old[(old.meeting == record["meeting"]) & (old.number == record["number"])].set_index("n")
        from hkjc_tabicl_features import is_valid_start

        ref = ref[ref.status.map(is_valid_start)]
        if set(ref.index) != {h["n"] for h in record["horses"]}:
            raise ValueError("partial sample field")
        for h in record["horses"]:
            baseline = ref.loc[h["n"]]
            if baseline.id != h["id"] or baseline.pos != h["pos"]:
                raise ValueError("sample identity differs")
            values = dict(raw=h["raw"], debut=float(h["debut"]))
            values.update({"m_" + k: v for k, v in h["m"].items()})
            values.update({"f_" + k: v for k, v in h["f"].items() if isinstance(v, (int, float))})
            for col in cols:
                v = values.get(col, np.nan)
                samples.append(
                    dict(
                        sample=path.stem,
                        date=record["date"],
                        number=record["number"],
                        n=h["n"],
                        id=h["id"],
                        field=col,
                        old=baseline[col],
                        new=v,
                        changed=not np.isclose(baseline[col], v, equal_nan=True, rtol=0, atol=1e-10),
                    )
                )
        evidence[path.name] = dict(**expected, runners=len(ref), sha256=digest(path))
    if len(evidence) != 3:
        raise ValueError("both registered samples and the original-PIT control are required")
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "sample-diff"
        stage.mkdir()
        df = pd.DataFrame(samples)
        df.to_csv(stage / "old-new.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
        (stage / "manifest.json").write_text(json.dumps(evidence, indent=2, sort_keys=True))
        publish_dir(stage, OUT / ("sample-diff-wxnr-policy-" + local()))
        print(
            df.groupby("sample")
            .agg(horses=("id", "nunique"), cells=("field", "size"), changed=("changed", "sum"))
            .to_string()
        )


def style_offsets():
    """Re-evaluate the existing draw-style adjustment on paired verified starters."""
    import pandas as pd
    from assemble import verified
    from rebuild import PACK
    from study import registered
    from hkjc_racing_engine import draw_style

    files = [PACK / "HKJC_Sections/run_style.json", OUT / "auxiliary/run_style_complete.json"]
    tables = [json.loads(path.read_text()) for path in files]
    ids = verified(OUT / "tables/runner_keys.csv.gz", registered())
    frame = source("labels").merge(ids, on=KEY, validate="one_to_one")
    records = []
    for rid, g in frame.groupby("race", sort=False):
        first = g.iloc[0]
        ctx = dict(venue="跑馬地" if first.x_hv else "沙田", distance=int(first.x_dist),
                   track="泥地" if first.x_awt else "草地")
        field = {r.n: dict(hkjc_horse_id=r.id, draw=r.x_draw) for r in g.itertuples()}
        if len(field) != first.x_field or not draw_style.group(ctx):
            raise ValueError("incomplete draw-style field")
        before, after = [draw_style.adjustments(field, ctx, first.date, t)[0] for t in tables]
        for n in field:
            records.append((first.date, rid, n, before[n], after[n]))
    df = pd.DataFrame(records, columns=[*KEY, "old_adjustment", "new_adjustment"])
    mask = ~np.isclose(df.old_adjustment, df.new_adjustment, atol=1e-10, rtol=0)
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        stage = Path(temp) / "style"
        stage.mkdir()
        df[mask].to_csv(stage / "changed.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
        report = dict(rows=len(df), changed_rows=int(mask.sum()), changed_races=int(df[mask].race.nunique()),
                      tables=[digest(f) for f in files], note="draw-style component before score rounding")
        (stage / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        publish_dir(stage, OUT / "style-diagnostics-wxnr-excluded")
        print(report, flush=True)
    return df.set_index(KEY).eval("new_adjustment - old_adjustment").rename("style_offset")


def price_sensitivity(pred, out):
    """Apply market input deltas with the retrained baseline probabilities and fixed fits."""
    base = inputs("baseline", pred)
    fits = {
        int(lo[:4]): calibration(base[(base.season == int(lo[:4])) & (base.part == "oof")])
        for lo, _ in SEASONS
    }
    controls = {"original": base}
    raw = source("baseline").set_index(KEY).raw
    for name in ("market", "gap_market"):
        corrected = source(name).set_index(KEY).raw
        offsets = (corrected - raw.reindex(corrected.index)).rename("offset")
        frame = base.merge(offsets, on=KEY, how="left", validate="many_to_one")
        if not np.isfinite(frame.offset).all():
            raise ValueError("missing input change")
        frame["blend_raw"] += frame.offset
        frame["z"] = frame.blend_raw / 10
        controls[name] = frame
    style = controls["gap_market"].merge(style_offsets(), on=KEY, how="left", validate="many_to_one")
    if not np.isfinite(style.style_offset).all():
        raise ValueError("incomplete draw-style comparison")
    style["blend_raw"] += style.style_offset
    style["z"] = style.blend_raw / 10
    controls["gap_style"] = style
    out.mkdir(exist_ok=True)
    for left, right in [("original", "market"), ("market", "gap_market"), ("original", "gap_market"),
                        ("gap_market", "gap_style")]:
        dest = out / (left + "-to-" + right)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            stage = Path(tmp) / "contrast"
            stage.mkdir()
            print("paired fixed-p diagnostic", left, right, flush=True)
            report = judge(controls[left], controls[right], fixed_fits=fits)
            report.update(
                diagnostic="fixed retrained baseline F2 probabilities and OOF blend coefficients",
                pred_sha256=digest(pred),
                left=left,
                right=right,
            )
            (stage / "paired.json").write_text(json.dumps(report, indent=2, allow_nan=False))
            publish_dir(stage, dest)
        print("wrote", dest, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", choices=["features", "prices", "profiles", "sample"])
    p.add_argument("--pred", type=Path)
    a = p.parse_args()
    if a.step == "features":
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            stage = Path(tmp) / "features"
            stage.mkdir()
            values = input_changes()
            (stage / "relative_inputs.json").write_text(json.dumps(values, indent=2, sort_keys=True))
            publish_dir(stage, OUT / "input-diagnostics-wxnr-excluded")
            print(values)
    elif a.step == "sample":
        smoke_diff()
    elif a.step == "profiles":
        profile_parity()
    elif a.pred is None:
        p.error("prices requires the retrained baseline --pred CSV and manifest")
    else:
        price_sensitivity(a.pred, OUT / "fixed-p-diagnostics-wxnr-excluded")
