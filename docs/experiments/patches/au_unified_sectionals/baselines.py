"""The pinned EXP-61 roster, target labels and prior-fold D11 blend. Dev only."""

from datetime import date, timedelta
import math
import hashlib
import io
from pathlib import Path
import sys

import numpy as np
import pandas as pd

import pack
import sectionals as s

sys.path.insert(0, str(s.HERE.parent / "au_tabicl_20261222"))
import evaluate as mix
from wongchoi_paths import control_state_root

LABEL_SHA = "1bc769324821e1316f1196c600cc93be270221184f33bdbcbdd8bf527cd0d645"


def pinned_csv(path, sha, **kwargs):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"{path.name} input fingerprint mismatch")
    return pd.read_csv(io.BytesIO(data), compression="gzip" if path.suffix == ".gz" else None, **kwargs)


def scores():
    key = ["race_id", "horse_no"]
    features = pinned_csv(
        pack.OFFICIAL / "features.csv.gz",
        pack.PINS["features"],
        usecols=key + ["horse", "date", "ability", "distance_m"],
    )
    labels = pinned_csv(pack.SCRATCH / "au-tabicl-20261222/full_v3/labels.csv.gz", LABEL_SHA)
    pred = pinned_csv(
        control_state_root() / "colab_queue/results/au-mix-rejudge-20261224/attempt-1/pred.csv",
        pack.D11_SHA,
        usecols=key + ["date", "fold", "p_win"],
    )
    for table in (features, labels, pred):
        if not table.race_id.str[:10].between(pack.FROM, pack.THROUGH).all():
            raise ValueError("outside dev")
    data = features.merge(labels, on=key, how="left", validate="1:1", indicator=True)
    if not data._merge.eq("both").all() or len(labels) != len(data):
        raise ValueError("dev labels do not match official field")
    data["finish_pos"] = mix._parse_finish_pos(data.finish_pos)
    panel = pred.merge(data, on=key + ["date"], validate="1:1")
    if len(panel) != len(pred):
        raise ValueError("missing D11 horse")
    panel, weights = fold_scores(panel)
    # Published EXP-61 prior-fold weights are reported to four decimals.
    if weights != {1: [0.1433, 0.8449], 2: [0.115, 0.8039], 3: [0.2233, 0.6876]}:
        raise ValueError("D11 reconstruction disagrees with EXP-61")
    return data.merge(panel[key + ["d11"]], how="left", on=key, validate="1:1")


def fold_scores(panel):
    panel = panel.copy()
    panel["z"] = panel.ability / 10
    panel["lt_win"] = mix._logit(panel.p_win)
    panel = panel[panel.finish_pos.eq(1).groupby(panel.race_id).transform("any")].copy()
    panel["d11"] = np.nan
    fold_weights = {}
    for fold in sorted(panel.fold.unique())[1:]:
        past, mask = panel[panel.fold < fold], panel.fold == fold
        if past.date.max() >= panel.loc[mask, "date"].min():
            raise ValueError("future D11 calibration")
        columns = ["z", "lt_win"]
        weights = mix.fit_weights(past, columns)
        fold_weights[int(fold)] = np.round(weights, 4).tolist()
        panel.loc[mask, "d11"] = panel.loc[mask, columns].to_numpy() @ weights
    return panel, fold_weights


def check_history(row, day):
    cutoff = date.fromisoformat(day) - timedelta(days=3)
    dates = [date.fromisoformat(d) for d in row["priors"]]
    if dates != sorted(set(dates), reverse=True) or len(dates) > 7 or any(d > cutoff for d in dates):
        raise ValueError("invalid history order, duplicate or three-day release boundary")
    for arm in s.ARMS:
        columns = s.feature_names(arm)
        for suffix in ("", "_older"):
            values = row[arm + suffix]
            if len(values) != len(columns) or any(
                v is not None and (type(v) not in (float, int) or not math.isfinite(v)) for v in values
            ):
                raise ValueError("invalid sectional vector")
            if len(dates) < (2 if suffix else 1) and any(v is not None for v in values):
                raise ValueError("features without historical evidence")
            for k, v in zip(columns, values):
                if k.startswith("missing_") and v is not None and not -1e-12 <= v <= 1 + 1e-12:
                    raise ValueError("invalid diagnostic missing fraction")


def fields(package):
    if (
        package["schema"] != "au-sectional-replay-v2"
        or package["source_sha256"] != pack.PINS
        or package["columns"] != {arm: s.feature_names(arm) for arm in s.ARMS}
    ):
        raise ValueError("unexpected replay schema")
    records = {(r["race_id"], r["horse_no"]): r for r in package["rows"]}
    if len(records) != len(package["rows"]):
        raise ValueError("duplicate feature row")
    output, excluded = [], {}
    for rid, group in scores().groupby("race_id", sort=True):
        day, meeting, number = rid.split("|")
        horses = []
        for r in group.itertuples():
            line = records.pop((rid, r.horse_no))
            check_history(line, day)
            h = dict(
                n=int(r.horse_no),
                name=r.horse,
                pos=None if pd.isna(r.finish_pos) else int(r.finish_pos),
                sp=None if pd.isna(r.sp) else float(r.sp),
                engine=r.ability,
                d11=None if pd.isna(r.d11) else float(r.d11),
                preday=line["preday"],
            )
            for arm in s.ARMS:
                for suffix in ("", "_older"):
                    name = arm + suffix
                    h[name] = dict(zip(package["columns"][arm], line[name]))
            horses.append(h)
        positions = [h["pos"] for h in horses]
        if (
            len(horses) < 4
            or any(p is None or p <= 0 for p in positions)
            or positions.count(1) != 1
            or sum(p <= 3 for p in positions) < 3
            or not np.isfinite(group.ability).all()
        ):
            excluded[rid] = "incomplete outcome or score"
            continue
        dist = group.distance_m.dropna().unique()
        output.append(
            dict(
                date=day,
                meeting=meeting,
                race=int(number),
                venue=meeting[11:].rsplit(" Race ", 1)[0],
                distance=int(dist[0]) if len(dist) == 1 else None,
                rows=horses,
            )
        )
    if records:
        raise ValueError("features outside roster")
    return output, excluded


def bsp_for_dev(races):
    """Only stage dated development inputs. The all-date loader would also open later files."""
    from datetime import datetime
    import tempfile
    import au_bsp

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        csv_root = root / "csv"
        csv_root.mkdir()
        for p in (au_bsp.CSV_GLOB_ROOT / "betfair_bsp").glob("dwbfpricesauswin*.csv"):
            day = datetime.strptime(p.stem[-8:], "%d%m%Y").date().isoformat()
            if pack.FROM <= day <= pack.THROUGH:
                (csv_root / p.name).symlink_to(p)
        for day in sorted({r["date"] for r in races}):
            if not pack.FROM <= day <= pack.THROUGH:
                raise ValueError("non-dev BSP request")
            source = au_bsp.LOG_ROOT / day
            if source.is_dir():
                (root / day).symlink_to(source, target_is_directory=True)
        return au_bsp.attach(races, au_bsp.load_all(root, [csv_root]))
