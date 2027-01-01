"""Population names and reporting groups shared by power, training and adjudication."""

import numpy as np

ARMS = ("A", "tour_split", "tier_split", "joint")
META = ["match_id", "date", "tour", "tier", "y"]


def groups(tour, tier, mapping):
    tour, tier = np.asarray(tour), np.asarray(tier)
    pool = np.array([mapping[t] for t in tier])
    result = {sex: tour == sex for sex in ("ATP", "WTA")}
    result.update({sex + "_main": (tour == sex) & (pool == "TOUR") for sex in ("ATP", "WTA")})
    result["lower"] = pool == "LOW"
    result.update({"tier_" + t: tier == t for t in sorted(mapping)})
    return result


def major(rows, days):
    return rows >= 200 and days >= 20


def validate_meta(frame, mapping, cutoff):
    import pandas as pd

    if frame.empty or not set(META) <= set(frame):
        raise ValueError("missing match metadata")
    ids = frame.match_id.astype(str)
    if not ids.str.fullmatch("[1-9][0-9]*").all() or ids.duplicated().any():
        raise ValueError("invalid or duplicate match_id")
    if (
        not frame.date.astype(str).str.fullmatch(r"\d{4}-\d{2}-\d{2}").all()
        or (frame.date > cutoff).any()
        or not pd.to_datetime(frame.date, format="%Y-%m-%d", errors="coerce").notna().all()
    ):
        raise ValueError("invalid or out-of-window date")
    if not frame.tour.isin(["ATP", "WTA"]).all() or not frame.tier.isin(mapping).all():
        raise ValueError("missing or unsupported tour/tier")
    for sex in ("ATP", "WTA"):
        if (frame.tier.str.startswith(sex + "_") & (frame.tour != sex)).any():
            raise ValueError("tour and tier disagree")
    if not frame.y.isin([0, 1]).all():
        raise ValueError("missing or invalid outcome")


def roster(frame):
    """Bind date, tour, tier, identity and outcome regardless of CSV ordering."""
    from hashlib import sha256

    canonical = frame[META].assign(match_id=frame.match_id.astype("int64"), y=frame.y.astype(int))
    data = canonical.sort_values("match_id").to_csv(index=False, lineterminator="\n")
    return sha256(data.encode()).hexdigest()
