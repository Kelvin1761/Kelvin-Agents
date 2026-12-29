"""Local proof that each packed job reproduces replay.py, horse by horse, before anything is enqueued.

Per job (season x group) it takes N races (at least 3), runs the Colab worker on the staged upload
files and the exact sanitized queue bundle, runs replay.py directly on the local sources, and
compares every field. The only allowed difference is the recorded engine stamp (Colab bundle vs
local tree); anything else, or any failed run, exits 1. One subprocess at a time, single races only.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_jobs as mj  # noqa: E402
from colab_replay import _collect_diffs  # noqa: E402

r = mj.r


def compare(packed, direct, engine):
    """Differences between a packed/Colab race line and a direct replay.py line (exact, no tolerance)."""
    problems = []
    for side, line, want in (("packed", packed, engine["colab"]), ("direct", direct, engine["local"])):
        if line.get("engine") != want:
            problems.append(f"{side} engine {line.get('engine')!r}, expected {want!r}")
    diffs = []
    strip = lambda line: {k: v for k, v in line.items() if k != "engine"}  # noqa: E731
    _collect_diffs(strip(packed), strip(direct), "", 0.0, diffs, {"max_abs_diff": 0.0})
    return problems + [f"{path}: {left!r} != {right!r}" for path, left, right, _ in diffs]


def one(path):
    lines = Path(path).read_text().splitlines()
    if len(lines) != 1:
        raise ValueError(f"{path}: expected one race, found {len(lines)}")
    return json.loads(lines[0])


def pick(keys, k):
    if len(keys) < k:
        raise ValueError("season has fewer races than the sample")
    return [tuple(keys[(2 * i + 1) * len(keys) // (2 * k)]) for i in range(k)]


def wrapper_env(content, bundle):
    """Same import path the Colab wrapper sets (repo root plus every bundled path)."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(PYTHONDONTWRITEBYTECODE="1")
    env["PYTHONPATH"] = os.pathsep.join(str(content / "repo" / p) for p in ("", *bundle))
    return env


def stage_content(job, summary, here, bundle_tree):
    """A local /content: the job's upload files, a copy of the queue bundle, and the corpus folder."""
    content = here / "content"
    content.mkdir(parents=True, exist_ok=True)
    for item in [summary["script"], *job["inputs"]]:
        src = Path(item["path"])
        if r.digest(src) != item["sha256"]:
            raise ValueError(f"{src} changed since make_jobs.py")
        dest = content / src.name
        if not dest.exists():
            shutil.copyfile(src, dest)
        elif r.digest(dest) != item["sha256"]:
            raise ValueError(f"{dest} differs from the packed file")
    if not (content / "repo").exists():
        shutil.copytree(bundle_tree, content / "repo")  # worker 會喺自己份副本加凍結欄名檔
    corpus = content / "corpus"
    if not corpus.exists():  # 用副本唔用連結：worker 會寫返馬匹往績檔入去
        subprocess.run(["cp", "-cR", summary["upload_corpus"], str(corpus)], check=True)
    return content


def direct_command(summary, group, meeting, number, out):
    """replay.py on the local sources for one race (same arguments check_jobs.py used for the samples)."""
    day = meeting[:10]
    src = {k: v["path"] for k, v in summary["sources"].items()}
    cmd = [sys.executable, str(HERE / "replay.py"), "--corpus", summary["corpus"]]
    cmd += ["--history", str(Path(src["market"]).parent), "--base", src["base"]]
    cmd += ["--since", day, "--until", day, "--race", str(number), "--out", str(out)]
    if group == "control":
        cmd += ["--pit-only-control", "--original-pit", src["pit_original"]]
    return cmd


def run_sample(job, summary, here, content, meeting, number):
    tag = f"{meeting}-R{number}"
    packed = content / f"sample-{tag}.jsonl"
    direct = here / "direct" / f"{tag}.jsonl"
    logs = here / "logs"
    for folder in (direct.parent, logs):
        folder.mkdir(parents=True, exist_ok=True)
    direct_cmd = direct_command(summary, job["group"], meeting, number, direct)
    runs = dict(
        packed=(
            [sys.executable, str(content / "replay_worker.py"), "--content", str(content), "--sample-race", meeting, str(number)],
            content / "repo",
            wrapper_env(content, summary["bundle"]),
        ),
        direct=(direct_cmd, HERE, dict(os.environ, PYTHONDONTWRITEBYTECODE="1")),
    )
    result = dict(job=job["id"], group=job["group"], season=job["season"], meeting=meeting, number=number)
    result.update(packed=str(packed), direct=str(direct))
    for side, (cmd, cwd, env) in runs.items():
        log = logs / f"{tag}-{side}.log"
        with log.open("w") as stream:
            code = subprocess.run(cmd, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode
        if code:
            result.update(ok=False, error=f"{side} exit {code}; see {log}")
            return result
    marker = json.loads((content / (packed.name + ".complete.json")).read_text())
    diffs = compare(one(packed), one(direct), summary["engine"])
    if not marker.get("complete") or not marker.get("sample") or marker.get("races") != 1:
        diffs.insert(0, f"bad sample marker {marker}")
    result.update(ok=not diffs, horses=marker.get("horses"), diff_count=len(diffs), diffs=diffs[:20])
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=Path, default=mj.OUT / "jobs.json")
    p.add_argument("--per-season", type=int, default=3)
    p.add_argument("--only", action="append", help="job id, repeatable; other jobs keep their earlier results")
    a = p.parse_args()
    if a.per_season < 3:
        p.error("每季最少 3 場")
    if not r.ARCHIVE.parent.is_mount():
        raise RuntimeError("external archive is offline")
    import engine_fingerprint

    summary = json.loads(a.jobs.read_text())
    src = {k: Path(v["path"]) for k, v in summary["sources"].items()}
    if src["pit_clean"].parent != src["market"].parent or src["run_style"].parent.parent != src["market"].parent.parent:
        raise ValueError("sources are not laid out the way replay.py reads them")
    for key, item in summary["sources"].items():
        if r.digest(Path(item["path"])) != item["sha256"]:
            raise ValueError(f"source {key} changed since make_jobs.py")
    bundle_tree = a.jobs.parent / "bundle" / summary["commit"] / "repo"
    found = dict(colab=engine_fingerprint.local(bundle_tree), local=engine_fingerprint.local())
    if found != summary["engine"]:
        raise ValueError(f"engine fingerprints changed since make_jobs.py: {found} vs {summary['engine']}")
    root = a.jobs.parent / "check"
    report_path = root / "report.json"
    old = json.loads(report_path.read_text()) if report_path.exists() else {}
    keep = []
    if a.only and (old.get("commit"), old.get("engine")) == (summary["commit"], summary["engine"]):
        keep = [s for s in old["samples"] if s["job"] not in a.only]
    results = []
    for job in summary["jobs"]:
        if a.only and job["id"] not in a.only:
            continue
        config = json.loads(Path(job["config"]).read_text())
        here = root / job["id"]
        content = stage_content(job, summary, here, bundle_tree)
        for meeting, number in pick(config["expected_races"], a.per_season):
            res = run_sample(job, summary, here, content, meeting, number)
            print(job["id"], meeting, number, "OK" if res["ok"] else "DIFF", res.get("error") or res.get("diffs", [])[:3], flush=True)
            results.append(res)
    samples = keep + results
    report = dict(
        schema="hkclean-replay-check/v1",
        commit=summary["commit"],
        engine=summary["engine"],
        per_season=a.per_season,
        ok=bool(samples) and all(s["ok"] for s in samples),
        samples=samples,
    )
    root.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    bad = [s for s in results if not s["ok"]]
    print(len(results) - len(bad), "/", len(results), "samples identical; report", report_path)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
