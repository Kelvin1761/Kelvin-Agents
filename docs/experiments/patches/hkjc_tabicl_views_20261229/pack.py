"""Build the three private HKJC research packs locally. No queue or submission API."""
import argparse
from datetime import date
import inspect
import json
from pathlib import Path
import sys
import tempfile

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
ARCHIVE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
for folder in (REPO / ".agents/scripts", REPO / ".agents/skills/shared_racing",
               REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto",
               HERE.parent / "racing_blend_refit_20261228", HERE.parent / "hkjc_tabicl_20261222"):
    sys.path.insert(0, str(folder))
import colab_queue
from eval_metrics import complete_top_three
from hkjc_tabicl_cloud import feats, sha256
from pack_au import split_csv_under_limit
from pack_hkjc import _sig
from run_tabicl import SEASONS
from run_fold import RUNNER_COLUMNS
from judge import check_summary

BASE = ARCHIVE / "hkjc-surface-credit-20261222/v2"
SOURCES = [*(ARCHIVE / "hkjc-tabicl-20261222/v2" / f"features_{i}.csv" for i in range(3)),
           BASE / "base.jsonl", BASE / "retest3/draw_SD.jsonl",
           Path.home() / "WongChoiData/WongChoiControl/colab_queue/results/tabicl-v2-20261222/attempt-1/pred.csv"]
HASHES = ["f72d308366bd58874aaa31bba0e92033d2c49fdcdfc7b3d9e7701b8ef3c0fff1",
          "2bf188ed0be972a5fcfed95359b22e69abd8a9488c57a339beffd0c6dbd7ab4c",
          "9a16518ddb1996978671ca2b568be67180dff04d4f6d48926092d742558f3601",
          "72c74c745ffd8963f0970226d22b0171c77cddaeb5399b053bf8918e740c6ec6",
          "6c2600c98494b81a08345fdc433f5fa9c3e6e7d650b5b088e07630b0f4345985",
          "bec97a03b132a3f50151feec4e68992d4a66eecb770a8a82acfb5518f19ee0b5"]
COLUMNS = colab_queue.HKJC_VIEW_COLUMNS
FIELDS = [c for c in COLUMNS if c not in (*RUNNER_COLUMNS, "pos")]


def replay_scores(features, base_path, sd_path):
    def read(path):
        with path.open() as stream:
            rows = [r for r in map(json.loads, stream) if "horses" in r]
        by_id = {(r["date"], r["meeting"], r["race"]): r for r in rows}
        if len(by_id) != len(rows):
            raise ValueError("duplicate replay race")
        return by_id

    base, sd = read(base_path), read(sd_path)
    if base.keys() != sd.keys():
        raise ValueError("base/SD meetings differ")
    signatures = {_sig(key[0], ((h["n"], h["raw"]) for h in r["horses"])): key for key, r in base.items()}
    if len(signatures) != len(base):
        raise ValueError("ambiguous replay signature")
    scores = []
    for rid, g in features.groupby("race", sort=False):
        key = signatures.pop(_sig(g.date.iloc[0], zip(g.n, g.raw)))
        for r in (base[key], sd[key]):
            if {h["n"]: h["pos"] or 99 for h in r["horses"]} != dict(zip(g.n, g.pos)):
                raise ValueError("source field or race results disagree")
        scores.extend((key[0], rid, h["n"], h["raw"]) for h in sd[key]["horses"])
    if signatures:
        raise ValueError("missing feature races")
    return pd.DataFrame(scores, columns=[*RUNNER_COLUMNS, "sd_raw"])


def validate(df):
    in_dev = df.date.between(colab_queue.HKJC_DEV_START.isoformat(), colab_queue.HKJC_DEV_END.isoformat())
    if df.empty or df.duplicated(["race", "n"]).any() or not in_dev.all():
        raise ValueError("duplicate runner, empty data or outside HKJC dev")
    for day in df.date.unique():
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("invalid race date")
    for c in ("race", "n", "pos", "x_field"):
        if not ((df[c] > 0) & (df[c] == np.floor(df[c]))).all():
            raise ValueError("invalid or missing identity, field size or placing")
    if np.isinf(df[FIELDS].to_numpy(float)).any():
        raise ValueError("nonfinite feature")
    groups = df.groupby("race")
    context = ["date", "x_field", "x_dist", "x_awt", "x_hv"]
    if (df[context].isna().any().any() or groups[context].nunique().ne(1).any().any()
            or not groups.size().eq(groups.x_field.first()).all()
            or not df.x_dist.gt(0).all() or not df[["x_awt", "x_hv"]].isin([0, 1]).all().all()):
        raise ValueError("incomplete or conflicting race context")
    if not np.isfinite(df.sd_raw).all() or not ((df.pos <= df.x_field) | (df.pos == 99)).all():
        raise ValueError("invalid engine score or placing")
    for _, g in groups:
        if not complete_top_three([dict(horse_no=n, placing=p) for n, p in zip(g.n, g.pos)]):
            raise ValueError("incomplete or contradictory top three")


def stage(df, old, dest, *, synthetic):
    validate(df)
    expected_old = 0
    old = old.loc[old.group == "F2"]
    scripts = {}
    refs = []
    template = (HERE / "run_fold.py").read_text()
    template = template.replace("from hkjc_tabicl_cloud import feats, sha256",
                                inspect.getsource(feats) + "\n" + inspect.getsource(sha256))
    template = template.replace("from judge import check_summary", inspect.getsource(check_summary))
    for lo, hi in SEASONS:
        fold = int(lo[:4])
        folder = dest / str(fold)
        folder.mkdir()
        frame = df.loc[df.date <= hi, COLUMNS].sort_values(RUNNER_COLUMNS).copy()
        days = sorted(frame.loc[frame.date < lo, "date"].unique())
        if len(days) < 4 or not frame.date.ge(lo).any():
            raise ValueError("missing training or test season")
        cut = days[int(.7 * len(days))]
        ref = df.loc[df.date.between(cut, hi), [*RUNNER_COLUMNS, "pos", "raw", "sd_raw"]].copy()
        ref["season"] = fold
        ref["part"] = np.where(ref.date < lo, "oof", "test")
        keys = [*RUNNER_COLUMNS, "season", "part"]
        match = ref.merge(old.loc[old.season == fold, [*keys, "pos", "raw", "p"]], on=keys,
                          how="outer", validate="one_to_one", suffixes=("", "_old"), indicator=True)
        if (not match._merge.eq("both").all() or not match.pos.eq(match.pos_old).all()
                or not np.allclose(match.raw, match.raw_old, rtol=0, atol=1e-6)
                or not match.p.between(0, 1).all()):
            raise ValueError("frozen F2 keys, dates, scores, labels or probabilities disagree")
        refs.append(match[[*keys, "pos", "sd_raw", "p"]])
        expected_old += len(match)
        frame.loc[(frame.date >= lo) | (frame.pos == 99), "pos"] = np.nan
        # Serialize once at the requested precision, then use the shared byte-limited splitter.
        for col in frame.select_dtypes(include="number"):
            frame[col] = frame[col].map(lambda v: "%.7g" % v if pd.notna(v) else "")
        shards = split_csv_under_limit(frame, folder, "dev")
        if len(shards) + 1 > 20:
            raise ValueError("too many files including the standalone script")
        cleared = "hkjc" in colab_queue.DOMAIN_COLUMNS
        for path in shards:
            colab_queue.colab_job.validate_queue_member(path, date.fromisoformat(hi), scan_all_values=True)
            if cleared:
                colab_queue.validate_domain_csv(path, "hkjc", date.fromisoformat(hi), set())
        counts = {part: int(n) for part, n in match.part.value_counts().items()}
        plan = dict(fold=fold, lo=lo, hi=hi, cut=cut, counts=counts, cleared=cleared, synthetic=synthetic,
                    files={p.name: sha256(p) for p in shards})
        run = folder / "run.py"
        run.write_text(template.replace("PLAN = None  # replaced by pack.py", "PLAN = " + repr(plan)))
        colab_queue.colab_job.scan_sensitive_file(run)
        if cleared and not synthetic:
            colab_queue.validate_hkjc_views_pack(run, shards)
        scripts[str(fold)] = dict(script=sha256(run), counts=counts, cut=cut,
                                  gpu="L4", gpu_fallbacks=["T4"], pip=["tabicl==2.2.1"],
                                  timeout=3600, est_cu={2021: .42, 2022: .56, 2023: .84}[fold])
    if expected_old != len(old):
        raise ValueError("unexpected archived F2 season")
    # Private reference retains the original binary64 values. Only the seven-digit CSVs are staged remotely.
    ref_path = dest / "reference.jsonl"
    with ref_path.open("w") as stream:
        for row in pd.concat(refs).to_dict("records"):
            stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
    manifest = dict(reference=sha256(ref_path), folds=scripts, synthetic=synthetic, cleared=cleared,
                    missing_domain=None if cleared else "hkjc", columns=COLUMNS)
    (dest / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
    return manifest


def build(out):
    if [sha256(p) for p in SOURCES] != HASHES:
        raise ValueError("development source fingerprint mismatch")
    f = pd.concat([pd.read_csv(p, usecols=[*COLUMNS, "raw"]) for p in SOURCES[:3]], ignore_index=True)
    f = f.merge(replay_scores(f, *SOURCES[3:5]), on=RUNNER_COLUMNS, validate="one_to_one")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        staged = Path(tmp) / "pack"
        staged.mkdir()
        manifest = stage(f, pd.read_csv(SOURCES[-1]), staged, synthetic=False)
        if out.exists():
            def files(root):
                return {p.relative_to(root): sha256(p) for p in root.rglob("*") if p.is_file()}
            if files(staged) != files(out):
                raise ValueError("existing pack differs, use a new directory")
        else:
            staged.rename(out)
    return manifest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    manifest = build(args.out)
    if not manifest["cleared"]:
        raise SystemExit("本機包已驗；DOMAIN_COLUMNS 缺 hkjc，禁止提交。涉及欄位：" + ",".join(COLUMNS))
    print("local pack verified", args.out)
