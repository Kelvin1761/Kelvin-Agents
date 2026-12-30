"""Rebuild the power populations from the registered dev roster before any training."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from judge import KEY, FROZEN_BLEND, align_labels, blend_receipt, match, _blend_series, _to_ruler_races
from history import BASE_SHA, require_frozen
import au_logloss_ruler as ruler


def bsp_prices(rows, out):
    """Stage only the WIN CSVs and logger directories for registered development dates."""
    from datetime import date
    import tempfile
    import au_bsp
    from history import CLEAN_SINCE, END

    dates = sorted(set(rows.date))
    if not dates or dates[0] < CLEAN_SINCE or dates[-1] > END:
        raise ValueError("BSP supplement requires frozen dev days")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        staging = Path(tmp)
        dirs = []
        for i, source in enumerate(au_bsp.default_csv_dirs()):
            dest = staging / f"csv-{i}"
            dest.mkdir()
            dirs.append(dest)
            for day in dates:
                path = source / date.fromisoformat(day).strftime("dwbfpricesauswin%d%m%Y.csv")
                if path.is_file():
                    (dest / path.name).symlink_to(path)
        for day in dates:
            if (au_bsp.LOG_ROOT / day).is_dir():
                (staging / day).symlink_to(au_bsp.LOG_ROOT / day, target_is_directory=True)
        index = au_bsp.load_all(staging, dirs)
    races = []
    for rid, g in rows.groupby("race_id"):
        day, meeting, race = rid.split("|")
        if not g.date.eq(day).all():
            raise ValueError("dev date and race ID disagree")
        races.append(
            dict(
                date=day,
                race_id=rid,
                meeting=meeting,
                race=int(race),
                rows=[dict(n=r.horse_no, name=r.horse) for r in g.itertuples()],
            )
        )
    coverage = au_bsp.attach(races, index)
    (out / "bsp_coverage.json").write_text(json.dumps(coverage, indent=2) + "\n")
    return pd.DataFrame([(r["race_id"], h["n"], h["bsp"]) for r in races for h in r["rows"]], columns=[*KEY, "bsp"])


def verify_mixed(races, expected):
    if races != expected:
        raise ValueError("mixed baseline runner or score mismatch")


def baselines(features, labels, tabicl, mixed_base, out):
    for name, path in (("features", features), ("labels", labels), ("tabicl", tabicl)):
        require_frozen(path, name)
    rows = align_labels(pd.read_csv(features), pd.read_csv(labels))
    expected = sorted(rows.date.unique())[60:]
    tab = pd.read_csv(tabicl)[KEY + ["p_win"]]
    mix = match(rows[rows.date.isin(expected)], tab)
    params = blend_receipt.frozen()
    if params["frozen_sha256"] != FROZEN_BLEND or len(expected) != 50:
        raise ValueError("unexpected mixed baseline")
    params["clip"] = blend_receipt.CLIP
    mix["blend"] = _blend_series(mix, "ability", params)
    blended = _to_ruler_races(mix, "blend")
    verify_mixed(blended, json.loads(mixed_base.read_text())["races"])
    pure = _to_ruler_races(rows, "ability")
    (out / "pure.json").write_text(json.dumps({"races": pure}, allow_nan=False))
    summary = {
        "frozen_inputs": BASE_SHA,
        "engine_sha256": hashlib.sha256((out / "pure.json").read_bytes()).hexdigest(),
        "mixed_sha256": hashlib.sha256(mixed_base.read_bytes()).hexdigest(),
    }
    for name, races in (("engine", pure), ("blend", blended)):
        scored = ruler.scored_days(races)
        summary[name] = dict(
            races=len(races),
            runners=sum(len(r["rows"]) for r in races),
            days=len({r["date"] for r in races}),
            scored_days=len(scored),
            scored_runners=sum(len(r["rows"]) for r in races if r["date"] in scored),
        )
    (out / "baselines.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    import sys

    baselines(*(Path(s) for s in sys.argv[1:]))
