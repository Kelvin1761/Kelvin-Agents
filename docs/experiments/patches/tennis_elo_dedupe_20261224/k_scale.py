#!/usr/bin/env python3
"""EXP-20261224-36：去重後嘅 Elo 更新幅度。2023–2025 揀，2026 確認一次。"""
import json
import sys
from pathlib import Path

import numpy as np

import run as R

GRID = (1, 1.25, 1.5, 1.75, 2, 2.5)


def fitted(data, scale):
    curve = R.elo_k_factor
    R.elo_k_factor = lambda n: scale * curve(n)
    try:
        return R.ratings(data)
    finally:
        R.elo_k_factor = curve


def selection_targets(rows):
    return [r for r in rows if "2023-01-01" <= r["day"] <= "2025-12-31" and r["src"] != R.TE]


def confirmation_targets(rows, names, duplicates):
    gone = set(duplicates.values())
    window = [(i, r) for i, r in enumerate(rows) if R.START <= r["day"] <= R.END]
    return {"主要": [r for _, r in window if r["src"] != R.TE],
            "只得低級來源": [r for i, r in window if r["src"] == R.TE and i not in gone and "/" not in names[r["w"]][0] + names[r["l"]][0]]}


def main():
    rows, names = R.load()
    ids = R.identities(rows, names)
    data, _ = R.dedupe([r for r in ({**r, "w": ids.get(r["w"], r["w"]), "l": ids.get(r["l"], r["l"])} for r in rows) if r["w"] != r["l"]])
    past = selection_targets(rows)
    P = {k: R.predict(fitted(data, k), past, ids)[:, 0] for k in GRID}
    ok = np.all([np.isfinite(p) for p in P.values()], axis=0)
    if not ok.any():
        raise ValueError("no verified dates with common predictions for K selection")
    train = {k: float(-np.log(p[ok]).mean()) for k, p in P.items()}
    by_year = {y: {k: float(-np.log(p[ok & np.array([r["day"][:4] == y for r in past])]).mean()) for k, p in P.items()} for y in ("2023", "2024", "2025")}
    pick = min(train, key=train.get)
    print("2023–2025", int(ok.sum()), json.dumps(train), json.dumps(by_year), "揀", pick, flush=True)
    sets = confirmation_targets(rows, names, R.twins(rows))
    base, best, out = R.ratings(rows), fitted(data, pick), dict(train=train, by_year=by_year, pick=pick)
    for label, targets in sets.items():
        a, b = R.predict(base, targets, {}), R.predict(best, targets, ids)
        q = np.isfinite(a[:, 0]) & np.isfinite(b[:, 0])
        if not q.any():
            out[label] = dict(n=0, status="no verified paired predictions")
            continue
        week = np.array([r["d"] // 7 for r in targets])
        out[label] = {kind: R.compare(a[q, c], b[q, c], week[q]) for c, kind in enumerate(("整體", "場地"))}
        out[label]["斜率"] = [R.slope(a[q, 0]), R.slope(b[q, 0])]
        print(label, json.dumps(out[label], ensure_ascii=False), flush=True)
    Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
