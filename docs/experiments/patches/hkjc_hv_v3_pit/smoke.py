"""Run the packed worker locally on the three registered cards and verify the reference scores."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

import pack
import replay


def fingerprint(scores):
    encoded = json.dumps(sorted(scores), allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def check(rows, samples):
    expected = {(r["meeting"], r["race"]): r for r in samples}
    for r in rows:
        sample = expected.pop((r["meeting"], r["race"]))
        horses = r["horses"]
        if (
            fingerprint([(h["n"], h["v3"]) for h in horses]) != sample["official_v3_sha256"]
            or fingerprint([(h["n"], h["pos"], h["legacy"], h["trial"]) for h in horses]) != sample["legacy_sha256"]
            or r["prior_rows"] != sample["daily_prior_rows"]
            or r["surface_observed"] != sample["non_neutral_surface"]
        ):
            raise ValueError(f"reference mismatch: {r['meeting']} R{r['race']}")
    if expected:
        raise ValueError(f"missing smoke races: {sorted(expected)}")


def summary(row, field, params):
    """Engine and blended top four plus rank movement, from the same replay rows the fingerprints cover."""
    import judge

    arms, out = judge.pair(row, field, params), {}
    for base in ("engine", "blend"):
        a, b = arms[base, "v3"], arms[base, "legacy"]
        gaps = [abs(x["raw"] - y["raw"]) for x, y in zip(a["horses"], b["horses"])]
        out[base] = dict(
            changed=sum(g != 0 for g in gaps),
            max_abs_delta=round(max(gaps), 4),
            v3_top4=a["picks"][:4],
            legacy_top4=b["picks"][:4],
            ranks_changed=a["picks"] != b["picks"],
        )
    return out


def check_summaries(rows, samples, reference, params):
    expected = {(r["meeting"], r["race"]): r for r in samples}
    for row in rows:
        key = row["meeting"], row["race"]
        if summary(row, reference[key], params) != {b: expected[key][b] for b in ("engine", "blend")}:
            raise ValueError(f"reported ranking summary mismatch: {key}")


def main(job_path, frozen=None):
    job = json.loads(job_path.read_text())
    proof = json.loads((pack.HERE / "probe.json").read_text())
    if (
        job["repo_commit"] != replay.ENGINE_COMMIT
        or pack.digest(Path(job["script"])) != proof["worker_sha256"]
        or not job["hkjc_static_metadata"]
    ):
        raise ValueError("job does not match registered probe")
    with tempfile.TemporaryDirectory(dir=job_path.parent) as tmp:
        stage = Path(tmp)
        repo = stage / "repo"
        repo.mkdir()
        bundle = stage / "repo.tar.gz"
        pack.colab_replay.colab_job.build_bundle(
            pack.REPO, job["repo_bundle"], bundle, False, job["repo_commit"], hkjc_static_metadata=True
        )
        with tarfile.open(bundle) as archive:
            archive.extractall(repo)  # build_bundle checked paths and member types.
        for f in map(Path, job["input"]):
            (stage / f.name).symlink_to(f)
        corpus = Path(job["input_dir"][0])
        (stage / "corpus").mkdir()
        (stage / "corpus/hk_dev_racing").symlink_to(corpus / "hk_dev_racing", target_is_directory=True)
        for sample in proof["samples"]:
            meeting, n = sample["meeting"], sample["race"]
            pack.colab_replay._copy_meeting_files(
                corpus / "replay" / meeting,
                stage / "corpus/replay" / meeting,
                (f"Race_{n}_Logic.json", f"* Race {n} *.md", "*全日賽果.json"),
            )
        subprocess.run([sys.executable, job["script"], "--content", str(stage)], check=True)
        with (stage / "hv-paired.jsonl").open() as src:
            rows = [json.loads(line) for line in src]
        check(rows, proof["samples"])
        if frozen:
            import judge

            check_summaries(rows, proof["samples"], judge.read_reference(frozen), judge.model_blend.frozen())
    print("三場同正式回放逐匹對數一致，舊公式、試閘同逐日騎練重跑一致。")


if __name__ == "__main__":
    main(*(Path(a).resolve() for a in sys.argv[1:3]))
