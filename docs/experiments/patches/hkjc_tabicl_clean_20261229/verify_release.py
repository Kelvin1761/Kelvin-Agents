"""Replay the two acceptance cards and PIT control on workspace and deployed-base candidates."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from rebuild import HERE, OUT, PACK, REPO, ROOT, digest, publish_dir
from engine_fingerprint import local, production

BASE_COMMIT = "aad679b926293268001dbecf9ec4cd32afe5ff4c"
SCENARIOS = [("2024-03-03", 7, False), ("2021-10-20", 3, False), ("2024-03-03", 7, True)]
BUNDLE = (".agents/scripts", ".agents/skills/hkjc_racing", ".agents/skills/shared_racing",
          ".agents/skills/shared_wong_choi", "wongchoi_paths.py", "wongchoi_test_isolation.py",
          "docs/experiments/patches/hkjc_tabicl_20261222")
HK = ".agents/skills/hkjc_racing/"
PATCH_FILES = [HK + p for p in (
    "hkjc_daily_auto/hkjc_tabicl_features.py", "hkjc_daily_auto/hkjc_tabicl_paper.py",
    "hkjc_race_extractor/scripts/hkjc_pit_sections_build.py",
    "hkjc_reflector/scripts/hkjc_history_replay_build.py",
    "hkjc_reflector/scripts/hkjc_history_replay_profile.py", "hkjc_reflector/scripts/hkjc_history_replay_pit.py",
    "hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py",
    "hkjc_wong_choi_auto/scripts/hkjc_racing_engine/market_history.py",
)] + [".agents/skills/shared_wong_choi/learning_racing_time.py"]


def sample(root, folder, day, race, control):
    name = f"{day}-R{race}" + ("-original-pit" if control else "") + ".jsonl"
    folder = folder / local(root)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    cmd = [sys.executable, "-u", str(root / HERE.relative_to(REPO) / "replay.py"),
           "--corpus", str(PACK.parent), "--history", str(OUT / "history"),
           "--base", str(ROOT / "results/base.jsonl"), "--since", day, "--until", day,
           "--race", str(race), "--out", str(target)]
    if control:
        cmd.append("--pit-only-control")
    subprocess.run(cmd, cwd=root, env=dict(os.environ, PYTHONPATH=str(root), OPENBLAS_NUM_THREADS="1",
                   PYTHONDONTWRITEBYTECODE="1"), timeout=210, check=True)
    return target


def probe_name(manifest):
    return ("deployed-base-probe-" + manifest["release"] + "-" + manifest["patch_sha256"][:12]
            + "-" + manifest["worktree_candidate"] + "-" + manifest["candidate_engine"])


def verify(deployed):
    sha = subprocess.check_output(["git", "-C", str(deployed), "rev-parse", "HEAD"], text=True).strip()
    if local(deployed) != production(REPO, sha):
        raise ValueError("deployed engine differs from committed release")
    with tempfile.TemporaryDirectory(dir=REPO, prefix=".hkclean-probe-") as work:
        tree = Path(work)
        with subprocess.Popen(["git", "-C", str(REPO), "archive", sha, *BUNDLE], stdout=subprocess.PIPE) as ar:
            subprocess.run(["tar", "-xf", "-", "-C", work], stdin=ar.stdout, check=True)
            if ar.wait():
                raise ValueError("unable to stage deployed source")
        delta = subprocess.check_output(["git", "-C", str(REPO), "diff", BASE_COMMIT, "--", *PATCH_FILES])
        subprocess.run(["patch", "-p1", "-F", "0", "-s"], cwd=tree, input=delta, check=True)
        shutil.copytree(HERE, tree / HERE.relative_to(REPO))
        manifest = dict(release=sha, deployed_engine=local(deployed), candidate_engine=local(tree),
                        worktree_candidate=local(), samples={})
        import hashlib
        manifest["patch_sha256"] = hashlib.sha256(delta).hexdigest()
        (OUT / "smoke").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as temp:
            stage = Path(temp) / "deployed-base-probe"
            stage.mkdir()
            for case in SCENARIOS:
                work_sample = sample(REPO, OUT / "smoke", *case)
                release_sample = sample(tree, stage, *case)
                a, b = [json.loads(p.read_text()) for p in (work_sample, release_sample)]
                if (a.pop("engine") != manifest["worktree_candidate"] or
                        b.pop("engine") != manifest["candidate_engine"] or a != b):
                    raise ValueError(f"candidate replay differs across versions: {work_sample.name}")
                manifest["samples"][work_sample.name] = dict(runners=len(a["horses"]), sha256=digest(release_sample),
                                                             all_payload_fields_equal_except_engine=True)
            (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
            target = OUT / probe_name(manifest)
            publish_dir(stage, target)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    verify(Path.home() / "wongchoi-scheduler")
