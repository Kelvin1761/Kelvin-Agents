"""Sensitivity replay on the repaired copy. Original -35/-36 archives contain aggregates only."""
from collections import Counter

import numpy as np

from audit import HERE, day, elo, save_rows
import k_scale


def paired_stats(targets, probs, mask):
    mask = np.asarray(mask, dtype=bool) & np.all([np.isfinite(p) for p in probs.values()], axis=0)
    if not mask.any():
        return {"n": 0}
    weeks = np.array([r["d"] // 7 for r in targets])[mask]
    return {b + "-" + a: elo.compare(probs[a][mask], probs[b][mask], weeks)
            for a, b in (("B0", "D1"), ("B0", "D2"), ("D1", "D2"))}


def date_counts(targets):
    affected = [r for r in targets if r["legacy"] != r["guarded"]]
    return dict(unverified=sum(r["guarded"] is None for r in affected),
                guarded_minus_old_days=Counter(r["guarded"] - r["legacy"] for r in affected if r["guarded"] is not None),
                source_minus_old_days=Counter(r["d"] - r["legacy"] for r in affected))


def evaluate(c, rows):
    from incumbent import sha
    old, mixed = elo._linked_cutoffs(rows)
    new, mixed_new = elo.cutoffs(rows)
    c.execute("CREATE TEMP TABLE dev_people(id PRIMARY KEY)")
    c.executemany("INSERT INTO dev_people VALUES(?)", ((i,) for i in {r[k] for r in rows for k in ("w", "l")}))
    names = {i: (n, tour) for i, n, tour in c.execute("SELECT p.id,p.name,p.tour FROM dev_people d CROSS JOIN snap.players p WHERE p.id=d.id")}
    ids = elo.identities(rows, names)
    print("Computing rating histories on original source dates", flush=True)
    twins = elo.twins(rows)
    clean, _ = elo.dedupe(rows)
    merged = [{**r, "w": ids.get(r["w"], r["w"]), "l": ids.get(r["l"], r["l"])} for r in rows]
    merged, _ = elo.dedupe([r for r in merged if r["w"] != r["l"]])
    logs = {arm: (elo.ratings(data), m) for arm, data, m in [("B0", rows, {}), ("D1", clean, {}), ("D2", merged, ids)]}
    for r, a, b in zip(rows, old, new):
        r.update(cut=a, guarded=b, legacy=a)
    affected_events = {(r["ev"], r["day"][:4]) for r in rows if r["legacy"] != r["guarded"]}
    detail = {}
    def mark(r, role):
        record = detail.setdefault(r["id"], dict(id=r["id"], event=r["ev"], source=r["src"], source_date=r["day"],
                                              legacy=day(r["legacy"]), guarded=day(r["guarded"]), uses=[]))
        record["uses"].append(role)

    sets = elo.target_sets(rows, names, mixed, twins)
    out = {}
    first_long = min((r["d"] for r in sets["主要"] if r["d"] - r["legacy"] > 13), default=None)
    for group, targets in sets.items():
        probs = {arm: elo.predict(log, targets, m)[:, 0] for arm, (log, m) in logs.items()}
        finite = np.all([np.isfinite(p) for p in probs.values()], axis=0)
        affected = [r["guarded"] != r["legacy"] for r in targets]
        for r, flag, ok in zip(targets, affected, finite):
            if flag:
                mark(r, "-35 " + group + (" scored" if ok else " target without common prediction"))
                if ok:
                    mark(r, "-35 slope fit" if r["day"] < "2026-07-01" else "-35 calibrated scoring")
        out[group] = dict(targets=len(targets), affected_targets=sum(affected),
                          affected_scored=sum(int(f and ok) for f, ok in zip(affected, finite)),
                          date_counts=date_counts(targets), legacy=paired_stats(targets, probs, finite),
                          before_first_long_backdate=paired_stats(targets, probs, [
                              first_long is None or r["d"] < first_long for r in targets]),
                          drop_affected=paired_stats(targets, probs, [not f for f in affected]),
                          drop_whole_events=paired_stats(targets, probs, [
                              (r["ev"], r["day"][:4]) not in affected_events for r in targets]))
    past = k_scale.selection_targets(rows)
    grid = {"legacy": {}, "guarded": {}}
    masks = {}
    for scale in k_scale.GRID:
        log = logs["D2"][0] if scale == 1 else k_scale.fitted(merged, scale)
        for field, values in grid.items():
            for r in past:
                r["cut"] = r[field]
            p = elo.predict(log, past, ids)[:, 0]
            ok = np.isfinite(p)
            if not ok.any():
                raise ValueError("K selection has no common predictions")
            if not np.array_equal(masks.setdefault(field, ok), ok):
                raise ValueError("K-grid prediction coverage differs across scales")
            values[str(scale)] = dict(n=int(ok.sum()), loss=float(-np.log(p[ok]).mean()))
            if scale == 1 and field == "legacy":
                for r, used in zip(past, ok):
                    if r["legacy"] != r["guarded"]:
                        mark(r, "-36 K selection" if used else "-36 K selection target without prediction")
        del log
    for r in rows:
        r["cut"] = r["guarded"]
    guard_sets = elo.target_sets(rows, names, mixed_new, twins)
    for group, targets in guard_sets.items():
        if not targets:
            out[group]["guarded_replay"] = {"n": 0}
            continue
        probs = {arm: elo.predict(log, targets, m)[:, 0] for arm, (log, m) in logs.items()}
        out[group]["guarded_replay"] = paired_stats(targets, probs, [True] * len(targets))

    # -36 confirmation uses the undeduplicated target set and its own TE filter.
    pick = min(grid["legacy"], key=lambda k: grid["legacy"][k]["loss"])
    old_k_log = logs["D2"][0] if pick == "1" else k_scale.fitted(merged, float(pick))
    k_confirm = {}
    for group, targets in k_scale.confirmation_targets(rows, names, twins).items():
        if not targets:
            k_confirm[group] = {"n": 0}
            continue
        for r in targets:
            r["cut"] = r["legacy"]
        a = elo.predict(logs["B0"][0], targets, {})[:, 0]
        b = elo.predict(old_k_log, targets, ids)[:, 0]
        ok = np.isfinite(a) & np.isfinite(b)
        weeks = np.array([r["d"] // 7 for r in targets])
        changed = np.array([r["guarded"] != r["legacy"] for r in targets])
        for r, flag, scored in zip(targets, changed, ok):
            if flag:
                mark(r, "-36 " + group + (" scored" if scored else " target without common prediction"))
        masks = {"before_first_long_backdate": ok & np.array([first_long is None or r["d"] < first_long for r in targets]),
                 "legacy": ok, "drop_affected": ok & ~changed, "drop_whole_events": ok & np.array([
            (r["ev"], r["day"][:4]) not in affected_events for r in targets])}
        k_confirm[group] = {k: elo.compare(a[m], b[m], weeks[m]) if m.any() else {"n": 0} for k, m in masks.items()}
        k_confirm[group]["date_counts"] = date_counts(targets)
        if min(grid["guarded"], key=lambda k: grid["guarded"][k]["loss"]) == pick:
            for r in targets:
                r["cut"] = r["guarded"]
            a = elo.predict(logs["B0"][0], targets, {})[:, 0]
            b = elo.predict(old_k_log, targets, ids)[:, 0]
            mask = np.isfinite(a) & np.isfinite(b)
            k_confirm[group]["guarded_replay"] = elo.compare(a[mask], b[mask], weeks[mask]) if mask.any() else {"n": 0}
    archives = HERE.parent / "tennis_elo_dedupe_20261224"
    return dict(rows=len(rows), names_in_dev=len(names), identities=len(ids), archived_sha256={
        f: sha(archives / f) for f in ("result.json", "k_result.json")}, repaired_copy=True,
        exp35=out, exp36_grid=grid, exp36_confirmation=k_confirm,
        first_primary_source_day_backdated_over_13=day(first_long), exp36_selection_dates=date_counts(past),
        affected_source_minus_old=Counter((r["d"] - r["legacy"]) for r in rows if r["id"] in detail),
        detail=save_rows("elo", sorted(detail.values(), key=lambda r:r["id"])))
