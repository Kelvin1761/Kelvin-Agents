"""Run official secondary rulers against A0 using only saved dev OOF utilities."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from scipy.optimize import root

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from local_data import END, HK, ROOT, WORK, dev, digest, strict_venue_key
from rebuild import publish_dir

sys.path.insert(0, str(ROOT / ".agents/skills/shared_racing/scripts"))
import market_ruler


def records(df, arm):
    result, ranked = [], []
    for _, g in df.groupby("race", sort=False):
        first = g.iloc[0]
        day = dev(first.date)
        if g[["date", "meeting", "number"]].nunique().ne(1).any() or g.n.duplicated().any():
            raise ValueError("ambiguous race in saved utilities")
        header = dict(
            date=day,
            meeting=first.meeting,
            race=int(first.number),
            venue=strict_venue_key(first.meeting[11:]),
            awt=bool(first.x_awt),
        )
        horses = [
            dict(n=int(n), pos=int(pos), raw=float(z)) for n, pos, z in g[["n", "pos", arm]].itertuples(index=False)
        ]
        picks = [h["n"] for h in sorted(horses, key=lambda h: (-h["raw"], h["n"]))]
        ranked.append(dict(header, horses=horses, picks=picks))
        # Inject final prices by verified starter identity, before calling evaluate.
        # Rank is ambiguous for ties and multiple non-finishers.
        rows = [dict(name=str(h["n"]), pos=h["pos"], ability=h["raw"], sp=float(sp)) for h, sp in zip(horses, g.sp)]
        result.append(dict(header, rows=rows))
    return result, ranked


def verify_stationary(fn, original, races, use_model):
    """Refine only failed convex fits, using the official analytic score equations."""

    def gradient(w):
        return fn(w, races, use_model)[1] / len(races)

    w = root(gradient, original, method="lm").x
    before, after = (np.max(np.abs(gradient(v))) for v in (original, w))
    loss, refined_loss = (fn(v, races, use_model)[0] / len(races) for v in (original, w))
    if not np.isfinite([after, refined_loss]).all() or after > 1e-8 or refined_loss > loss + 1e-12:
        raise ValueError("could not verify convergence at original market objective")
    return w, dict(
        original=original.tolist(),
        verified=w.tolist(),
        gradient_before=before,
        gradient_after=after,
        loss_before=loss,
        loss_after=refined_loss,
    )


def checked_market(market):
    # Preserve the official result verbatim. In the sensitivity pass reuse the same
    # fits in the same order, replacing only a warned fit by its verified optimum.
    original_fit = market_ruler._fit
    fits, warnings = [], []

    def checked(fn, x0, races, use_model):
        count = len(market_ruler.FIT_FAILURES)
        w = original_fit(fn, x0, races, use_model)
        verified = w
        identity = (fn.__name__, use_model, len(races), races[0]["date"], races[-1]["date"], tuple(x0))
        if len(market_ruler.FIT_FAILURES) != count:
            verified, receipt = verify_stationary(fn, w, races, use_model)
            warnings.append(dict(fit=identity, **receipt))
        fits.append((identity, verified))
        return w

    kwargs = dict(price_key="sp", score_window=("2021-09-01", END))
    with patch.object(market_ruler, "_fit", checked):
        official = market_ruler.evaluate(*market, **kwargs)
    if official["mismatched_races"] or len(official["fit_failures"]) != len(warnings):
        raise ValueError("unresolved pairing or optimizer diagnostics")
    sensitivity = None
    if warnings:
        it = iter(fits)

        def verified_fit(fn, x0, races, use_model):
            key, value = next(it)
            if key != (fn.__name__, use_model, len(races), races[0]["date"], races[-1]["date"], tuple(x0)):
                raise ValueError("different refit in numerical verification")
            return value

        with patch.object(market_ruler, "_fit", verified_fit):
            sensitivity = market_ruler.evaluate(*market, **kwargs)
        if next(it, None) is not None:
            raise ValueError("incomplete replay of verified fits")
    return official, dict(warnings=warnings, sensitivity=sensitivity)


def run(arm):
    src = WORK / "local/utilities.csv.gz"
    frame = pd.read_csv(src, dtype={"status": str})
    if (
        frame.empty
        or set(frame.season) != {2020, 2021, 2022, 2023}
        or frame.duplicated(["date", "race", "n"]).any()
        or not np.isfinite(frame[["sp", arm, "A0"]]).all().all()
        or not frame.sp.gt(1).all()
    ):
        raise ValueError("incomplete OOF utilities or prices")
    dest = WORK / ("secondary-" + arm)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        tmp = Path(tmp)
        stage = tmp / "evidence"
        stage.mkdir()
        paths, market = [], []
        for label in ("A0", arm):
            rows, ranks = records(frame, label)
            market.append(rows)
            path = tmp / (label + ".jsonl")
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ranks))
            paths.append(str(path))
        script = HK / "hkjc_reflector/scripts/hkjc_replay_compare_v5.py"
        print(arm, "official ranking ruler", flush=True)
        with (stage / "ranking.txt").open("w") as log:
            subprocess.run(
                [sys.executable, "-B", str(script), *paths, "--window", "dev"],
                stdout=log,
                check=True,
                env=dict(
                    os.environ,
                    OPENBLAS_NUM_THREADS="1",
                    VECLIB_MAXIMUM_THREADS="1",
                    OMP_NUM_THREADS="1",
                    MKL_NUM_THREADS="1",
                ),
            )
        print(arm, "ranking complete, official m3", flush=True)
        assessment, verification = checked_market(market)
        (stage / "numerical-check.json").write_text(
            json.dumps(verification, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        )
        assessment["input_sha256"] = digest(src)
        (stage / "market.json").write_text(json.dumps(assessment, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        publish_dir(stage, dest)
    print(arm, "secondary rulers complete", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("A1", "A2", "A3"))
    with threadpool_limits(limits=1):
        run(parser.parse_args().arm)
