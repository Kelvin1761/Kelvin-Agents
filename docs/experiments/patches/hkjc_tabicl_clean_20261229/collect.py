"""Collect the eight queue results and hand each complete group to assemble.py.

Per job: queue record matches what make_jobs.py packed, outputs pass the queue's sha256 check,
complete marker, race count and engine stamp agree. Per group: four seasons, no race twice, none
missing, one stamp; the local check_jobs.py samples are re-compared with the Colab lines. Lines are
streamed into one merged file per group (season order). A Colab engine fingerprint that differs from the
local one (queue sanitizer) is passed to assemble.py with the sample comparison that proves equal scores.
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_jobs as mj  # noqa: E402
import replay_worker as worker  # noqa: E402
from check_jobs import compare, one  # noqa: E402

r = mj.r
SEASONS = [2020, 2021, 2022, 2023]


def queue_outputs(queue, job, args, summary):
    """Downloaded replay and marker for one done queue item, after proving it is the packed job."""
    path = queue.root / "done" / (job["id"] + ".json")
    if not path.is_file():
        raise ValueError(f"{job['id']}: 未完成或者唔喺 done")
    item = json.loads(path.read_text())
    got = item.get("args", {})
    same = [got.get(k) == args[k] for k in ("script", "input", "input_dir", "output", "repo_commit", "repo_bundle")]
    if item.get("id") != job["id"] or not all(same):
        raise ValueError(f"{job['id']}: 隊列單同 make_jobs.py 打包嘅唔一致")
    want = [summary["script"]["sha256"], *(i["sha256"] for i in job["inputs"])]
    if [h.get("sha256") for h in item.get("hashes", [])] != want:
        raise ValueError(f"{job['id']}: 上傳檔雜湊同打包時唔同")
    if not queue.outputs_ok(item, {"outputs": item.get("outputs", [])}):
        raise ValueError(f"{job['id']}: 結果缺失或者 sha256 唔符")
    paths = {Path(o["path"]).name: Path(o["path"]) for o in item["outputs"]}
    return [paths[Path(x).name] for x in args["output"]]


def read_job(replay, marker_path, config, engine, seen, out, keep):
    """Stream one season into `out`; refuse duplicates, foreign races, stamp drift or a marker mismatch."""
    marker = json.loads(Path(marker_path).read_text())
    if not marker.get("complete") or marker.get("sample") or marker.get("job_id") != config["job_id"]:
        raise ValueError(f"{config['job_id']}: complete 標記無效")
    expected = {tuple(k) for k in config["expected_races"]}
    if marker.get("races") != len(expected) or marker.get("engine") != engine:
        raise ValueError(f"{config['job_id']}: 標記場數 {marker.get('races')}／指紋 {marker.get('engine')} 唔符")
    sha, stamp, count = hashlib.sha256(), None, 0
    with Path(replay).open("rb") as stream:
        for line in stream:
            sha.update(line)
            race = json.loads(line)
            key = (race["meeting"], race["number"])
            here = {k: v for k, v in race.items() if k not in worker.RACE_FIELDS}
            if key in seen:
                raise ValueError(f"{config['job_id']}: {key} 重覆")
            if key not in expected or not line.endswith(b"\n"):
                raise ValueError(f"{config['job_id']}: {key} 唔屬於呢季")
            if here.get("engine") != engine or (stamp is not None and here != stamp):
                raise ValueError(f"{config['job_id']}: {key} 引擎／來源指紋唔一致")
            stamp = here
            seen.add(key)
            count += 1
            if key in keep:
                keep[key] = race
            out.write(line)
    if sha.hexdigest() != marker["replay_sha256"] or count != marker["races"] or stamp != marker["stamp"]:
        raise ValueError(f"{config['job_id']}: 結果檔同 complete 標記唔一致")
    return stamp


def collect_group(summary, group, queue, report, root):
    jobs = sorted((j for j in summary["jobs"] if j["group"] == group), key=lambda j: j["season"])
    if [j["season"] for j in jobs] != SEASONS:
        raise ValueError(f"{group}: 唔係四季各一張")
    samples = {(s["meeting"], s["number"]): s for s in report["samples"] if s["group"] == group}
    per_job = Counter(s["job"] for s in samples.values())
    if any(per_job[j["id"]] < 3 for j in jobs):
        raise ValueError(f"{group}: 本機抽樣唔夠每季 3 場，先行 check_jobs.py")
    keep = dict.fromkeys(samples)
    seen, expected, stamps = set(), set(), []
    dest = root / "merged" / f"replay-{group}.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        merged = Path(tmp) / dest.name
        with merged.open("xb") as out:
            for job in jobs:
                config_item = next(i for i in job["inputs"] if i["path"] == job["config"])
                if r.digest(Path(job["config"])) != config_item["sha256"]:
                    raise ValueError(f"{job['id']}: 本機 job 設定改咗")
                config = json.loads(Path(job["config"]).read_text())
                args = json.loads(Path(job["job_json"]).read_text())
                replay, marker = queue_outputs(queue, job, args, summary)
                expected |= {tuple(k) for k in config["expected_races"]}
                stamps.append(read_job(replay, marker, config, summary["engine"]["colab"], seen, out, keep))
                print(job["id"], "collected", len(config["expected_races"]), "races", flush=True)
        if seen != expected:
            raise ValueError(f"{group}: 漏 {len(expected - seen)} 場")
        if any(s != stamps[0] for s in stamps):
            raise ValueError(f"{group}: 四季用咗唔同引擎或者來源")
        diffs = []
        for key, sample in samples.items():
            found = compare(keep[key], one(sample["direct"]), summary["engine"]) if keep[key] else ["missing"]
            if found:
                diffs.append((key, found[:5]))
        if diffs:
            raise ValueError(f"{group}: Colab 同本機 replay.py 抽樣唔一致 {len(diffs)} 場：{diffs[:3]}")
        if dest.exists():
            if r.digest(dest) != r.digest(merged):
                raise ValueError(f"{dest} 已存在而內容唔同")
        else:
            os.link(merged, dest)
    return dest, len(seen), len(samples)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=Path, default=mj.OUT / "jobs.json")
    p.add_argument("--group", choices=("formal", "control", "both"), default="both")
    p.add_argument("--queue-root", type=Path, help="default: the live colab_queue root")
    a = p.parse_args()
    if not r.ARCHIVE.parent.is_mount():
        raise RuntimeError("external archive is offline")
    import colab_queue

    summary = json.loads(a.jobs.read_text())
    report = json.loads((a.jobs.parent / "check/report.json").read_text())
    if (report["commit"], report["engine"], report["ok"]) != (summary["commit"], summary["engine"], True):
        print("⛔ check_jobs.py 報告唔係呢批包或者未全部一致", file=sys.stderr)
        return 1
    queue = colab_queue.Queue(a.queue_root)
    for group in ("formal", "control") if a.group == "both" else (a.group,):
        try:
            dest, races, sampled = collect_group(summary, group, queue, report, a.jobs.parent)
        except ValueError as exc:
            print("⛔", exc, file=sys.stderr)
            return 1
        print(group, "merged", races, "races ->", dest, r.digest(dest), flush=True)
        import assemble

        engine = summary["engine"]
        proof = None
        if engine["colab"] != engine["local"]:
            # collect_group raised unless every sampled race matched the local replay runner by runner.
            proof = dict(
                local=engine["local"],
                colab=engine["colab"],
                sampled_races=sampled,
                sample_differences=0,
                sanitized=[c["path"] for c in summary["sanitized"]],
            )
        assemble.assemble(dest, group == "control", proof)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
