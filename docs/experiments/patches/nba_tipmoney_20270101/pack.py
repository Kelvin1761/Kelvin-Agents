"""Validate and seal the T4 job and the separate local judge. Does not submit anything."""

import argparse
import hashlib
import inspect
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipoff_20270101 import pack as tip_pack
from nba_opp_adv_20261231 import pack as shards
from nba_tipmoney_20270101 import build as current, power, market as M
from nba_tipoff_20270101 import build as tip
from nba_engine.new_base import tail
from nba_identity import availability_name_key, SUFFIXES
from nba_schedule import canonical_team_abbr, canonical_game_tag, TEAM_ALIASES
from nba_absence_share_20261231 import judge as ref

OLD_SHA = "22752c776a365d049668023eb05b8b08972d302c36f1790cfbb97eb98da3ff2c"


def seal_judge():
    funcs = [
        ref.weights,
        ref.pct,
        ref.boot,
        ref.holm,
        ref.ll1,
        ref.file_sha,
        ref.dev_day,
        tip.opp.us_day_ok,
        M.us_day,
        tail,
        availability_name_key,
        canonical_team_abbr,
        canonical_game_tag,
        M.devig_two_way_proportional,
    ]
    # M.us_day uses module-qualified references. Embed their original implementations once.
    defs = (
        "\n\n".join(inspect.getsource(f) for f in funcs)
        .replace("ref.dev_day(", "dev_day(")
        .replace("opp.us_day_ok(", "us_day_ok(")
    )
    constants = dict(
        SEED=ref.SEED,
        DRAWS=ref.DRAWS,
        HOLD=tuple(sorted(ref.HOLD)),
        HOLDOUT=tuple(sorted(tip.opp.HOLDOUT)),
        DEV_END=tip.opp.DEV_END,
        PROFIT_WINDOW=ref.PROFIT_WINDOW,
        SUFFIXES=SUFFIXES,
        TEAM_ALIASES=TEAM_ALIASES,
        STAT=M.STAT,
    )
    header = "\n".join(f"{k} = {v!r}" for k, v in constants.items())
    s = (HERE / "judge.py").read_text()
    start = s.index("# BEGIN shared functions")
    end = s.index("# END shared functions") + len("# END shared functions")
    return s[:start] + header + "\n\n" + defs + s[end:]


def pack(history, seal, out, smoke=False):
    if out.exists():
        raise FileExistsError(out)
    manifest = history / "manifest.json"
    if ref.file_sha(manifest) != OLD_SHA:
        raise ValueError("EXP-01 history manifest hash mismatch")
    old_spec = json.loads(manifest.read_text())
    design = json.loads((seal / "design.json").read_text())
    lines = seal / "lines.json"
    if design["exp"] != power.EXP or ref.file_sha(lines) != design["lines_sha"]:
        raise ValueError("local quote seal mismatch")
    if power.sensitivity(json.loads(lines.read_text())) != design["power"]:
        raise ValueError("power no longer matches the frozen rows")
    if not smoke and not design["power"]["opened"]:
        raise ValueError("all primary comparisons below design power 50%")
    data = Path(design["panel"])
    receipt = data / "receipt.json"
    audit = json.loads(receipt.read_text())
    if (
        ref.file_sha(receipt) != design["receipt"]
        or audit["q_counts"] != current.Q_COUNTS
        or audit["files"] != design["files"]
        or set(audit["files"]) != {"panel.csv", "box.csv", "index.csv"}
    ):
        raise ValueError("panel receipt mismatch")
    for name, h in design["files"].items():
        if ref.file_sha(data / name) != h:
            raise ValueError(f"local build changed: {name}")
    base = old_spec["header"][:106]
    test = pd.read_csv(data / "panel.csv").sort_values(["date", "game_id", "player_id"])
    if list(test) != [*base, *tip.A, *tip.S, *current.Q, *tip.L]:
        raise ValueError("unexpected inference columns")
    tip.validate_base(test[base], 2027)
    expected = len(test)
    if expected != json.loads(receipt.read_text())["eligible"]:
        raise ValueError("incomplete inference panel")
    if smoke:
        test = test.iloc[:200].copy()
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "pack"
        inputs = stage / "inputs"
        head, rows = shards.fmt(test.copy()).to_csv(index=False).split("\n", 1)
        shards.write_gz(inputs, "nba27", head, shards.chunk(head, rows.splitlines(), shards.CAP))
        pieces = []
        for name, h in sorted(old_spec["files"].items()):
            path = history / "inputs" / name
            if ref.file_sha(path) != h:
                raise ValueError("damaged EXP-01 training shard")
            if not smoke:
                shutil.copyfile(path, inputs / name)
                if ref.file_sha(inputs / name) != h:
                    raise ValueError("training shard changed while copying")
            else:
                # Smoke needs only a small 2025 train / 2026 calibration split.
                f = pd.read_csv(path)
                f = f[(f.date >= "2024-09-01") & (f.date < "2026-09-01")]
                pieces.append(f)
        if smoke:
            f = pd.concat(pieces).sort_values(["date", "game_id", "player_id"])
            hist = pd.concat([f[f.date < "2025-09-01"].tail(1600), f[f.date >= "2025-09-01"].head(600)])
            hist.to_csv(inputs / "nba.00.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
        paths = sorted(inputs.iterdir())
        columns = old_spec["columns"]
        spec = dict(
            files={p.name: ref.file_sha(p) for p in paths},
            hist_header=old_spec["header"],
            eval_header=list(test),
            years=[2025, 2026] if smoke else old_spec["years"],
            n_train=len(hist) if smoke else old_spec["rows"],
            n_test=len(test),
            smoke=smoke,
            columns=dict(A5=columns["A"], AS=columns["AS"], L10=columns["L"]),
            apply_columns=dict(A5=base[4:] + current.Q, AS=columns["AS"], L10=columns["L"]),
        )
        model = tip_pack.core()
        if (
            hashlib.sha256(model.encode()).hexdigest()
            != "9305515b8394854e9d5888b313679533dbdc56c33e51e8823348a44ded46e691"
        ):
            raise ValueError("EXP-01 model source changed")
        runner = stage / "run_colab.py"
        runner.write_text(
            (HERE / "run_colab.py")
            .read_text()
            .replace("SPEC = None", "SPEC = " + repr(spec), 1)
            .replace("MODEL_SOURCE = None", "MODEL_SOURCE = " + repr(model), 1)
        )
        job = dict(
            domain="nba",
            script=str(runner),
            input=list(map(str, paths)),
            gpu="T4",
            pip=["xgboost==3.4.1"],
            output=["/content/pred.npz", "/content/summary.json"],
            timeout=3600,
            title="EXP-20270101-02 NBA 臨場真盤口",
        )
        checked, reserved = tip_pack.colab_queue.validate_job(job, job["title"], 50, 1.0, 1)
        ids = [[r.date, int(r.game_id), int(r.player_id)] for r in test.itertuples()]
        local = dict(
            exp=power.EXP,
            smoke=smoke,
            files=spec["files"],
            keys=ids,
            model=hashlib.sha256(model.encode()).hexdigest(),
            runner_sha=ref.file_sha(runner),
            design=str((seal / "design.json").resolve()),
            design_sha=ref.file_sha(seal / "design.json"),
        )
        (stage / "manifest.json").write_text(json.dumps(local, sort_keys=True))
        (stage / "judge.py").write_text(seal_judge())
        if not smoke:
            checked.update(
                script=str((out / runner.name).resolve()),
                input=[str((out / "inputs" / p.name).resolve()) for p in paths],
            )
            (stage / "job.json").write_text(json.dumps(checked, sort_keys=True))
        stage.rename(out)
    print(
        f"{len(paths)} validated NBA shards; training {spec['n_train']}, inference {len(test)}, reserved CU {reserved}"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for k in ("history", "seal", "out"):
        ap.add_argument(k, type=Path)
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    pack(a.history, a.seal, a.out, a.smoke)
