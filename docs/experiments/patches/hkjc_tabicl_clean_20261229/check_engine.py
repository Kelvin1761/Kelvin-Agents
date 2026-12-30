"""Engine-equivalence receipt: rerun the check_jobs.py samples with today's tree and compare them to the stored lines.

The four-season replay was packed under one engine fingerprint (jobs.json engine.local). When the working
tree has moved on (here: only the offline hkjc_eval_harness.py differs), this reruns every sampled race in
replay-jobs/check/report.json through the same replay.py command check_jobs.py used, and compares each new
line with the stored direct output horse by horse, field by field (exact, no tolerance). Only the engine
stamp may differ, and only as packed-local -> local(). All identical: writes
OUT/engine-equivalence/<local()>.json. Any difference, failed run or short sample: exit 1, nothing written.
One subprocess at a time; never touches the queue.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_jobs as mj  # noqa: E402
from check_jobs import compare, direct_command, one  # noqa: E402

r = mj.r
MIN_RACES = 24
SCHEMA = "hkclean-engine-equivalence/v1"


def receipt_path(engine):
    return r.OUT / "engine-equivalence" / f"{engine}.json"


def samples_of(report, summary):
    """The report's stored local samples, after checking they belong to this pack and cover every job."""
    if (report.get("commit"), report.get("engine"), report.get("ok")) != (summary["commit"], summary["engine"], True):
        raise ValueError("check_jobs.py 報告唔係呢批包或者未全部一致")
    samples = report["samples"]
    races = {(s["group"], s["meeting"], s["number"]) for s in samples}
    per_job = Counter(s["job"] for s in samples)
    if len(races) != len(samples) or len(samples) < MIN_RACES or any(per_job[j["id"]] < 3 for j in summary["jobs"]):
        raise ValueError(f"抽樣唔夠：{len(samples)} 場（要 ≥{MIN_RACES}，每張單 ≥3）或者有重覆")
    if not all(s["ok"] for s in samples):
        raise ValueError("報告入面有未一致嘅抽樣")
    return samples


def verify(report, summary, now, rerun):
    """Compare rerun(sample) -> new line path with each stored direct line. Returns (rows, problems)."""
    packed_local = summary["engine"]["local"]
    stamps = dict(colab=now, local=packed_local)  # compare(): first line must carry now, second packed_local
    rows, problems = [], []
    for s in samples_of(report, summary):
        stored = Path(s["direct"])
        fresh = rerun(s)
        found = compare(one(fresh), one(stored), stamps) if fresh else ["rerun failed"]
        rows.append(
            dict(
                job=s["job"], group=s["group"], season=s["season"], meeting=s["meeting"], number=s["number"],
                horses=len(one(stored)["horses"]), stored_sha256=r.digest(stored),
                rerun_sha256=r.digest(fresh) if fresh else None, differences=len(found),
            )
        )
        if found:
            problems.append((s["meeting"], s["number"], s["group"], found[:5]))
        print(s["meeting"], s["number"], s["group"], "OK" if not found else "DIFF", found[:3], flush=True)
    return rows, problems


def build_receipt(report_path, summary, now, rows):
    return dict(
        schema=SCHEMA,
        packed_local=summary["engine"]["local"],
        packed_colab=summary["engine"]["colab"],
        engine=now,
        commit=summary["commit"],
        sampled_races=len(rows),
        differences=sum(x["differences"] for x in rows),
        races=rows,
        report_sha256=r.digest(report_path),
    )


def write_receipt(info):
    if info["differences"] or info["sampled_races"] < MIN_RACES or info["sampled_races"] != len(info["races"]):
        raise ValueError("唔寫收據：抽樣唔一致或者唔夠")
    text = json.dumps(info, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    return mj.write_once(receipt_path(info["engine"]), text)


def subprocess_rerun(summary, root):
    def rerun(s):
        tag = f"{s['meeting']}-R{s['number']}-{s['group']}"
        out = root / "runs" / f"{tag}.jsonl"
        logs = root / "logs"
        for folder in (out.parent, logs):
            folder.mkdir(parents=True, exist_ok=True)
        cmd = direct_command(summary, s["group"], s["meeting"], s["number"], out)
        with (logs / f"{tag}.log").open("w") as stream:
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            code = subprocess.run(cmd, cwd=HERE, env=env, stdout=stream, stderr=subprocess.STDOUT).returncode
        return None if code else out

    return rerun


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=Path, default=mj.OUT / "jobs.json")
    a = p.parse_args()
    if not r.ARCHIVE.parent.is_mount():
        raise RuntimeError("external archive is offline")
    import engine_fingerprint

    summary = json.loads(a.jobs.read_text())
    for name, item in summary["sources"].items():
        if r.digest(Path(item["path"])) != item["sha256"]:
            print(f"⛔ source {name} changed since make_jobs.py", file=sys.stderr)
            return 1
    report_path = a.jobs.parent / "check/report.json"
    report = json.loads(report_path.read_text())
    now = engine_fingerprint.local()
    root = r.OUT / "engine-equivalence" / now
    try:
        rows, problems = verify(report, summary, now, subprocess_rerun(summary, root))
        if problems:
            print(f"⛔ {len(problems)} 場同儲存嘅本機輸出唔一致，唔寫收據：{problems[:3]}", file=sys.stderr)
            return 1
        path = write_receipt(build_receipt(report_path, summary, now, rows))
    except ValueError as exc:
        print("⛔", exc, file=sys.stderr)
        return 1
    print(len(rows), "races identical", summary["engine"]["local"], "->", now, "receipt", path,
          hashlib.sha256(path.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
