"""Reproduce the development-only power screen. No candidate models or network calls."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from data import HERE, SOURCE_MANIFESTS, engine_races, reference, study
import power_precheck

SCENARIOS = {"refresh": (3, .5), "decay": (1, .25), "trigger": (2, .05), "recent": (2, .5)}


def run_one(base, arm, eligible, temp):
    gap, coverage = SCENARIOS[arm]
    command = [sys.executable, str(HERE / "age_power.py" if eligible else power_precheck.__file__),
               "--platform", "hkjc", str(base), "--gap-pp", str(gap), "--coverage", str(coverage),
               "--seeds", "5", "--null", "50", "--window", "dev"]
    info = json.loads(subprocess.check_output(command, env=dict(os.environ, TMPDIR=str(temp)), text=True))
    if len(info["runs"]) != 5 or any(run["verdict"] not in ("PASS", "REJECT") for run in info["runs"]):
        raise ValueError(info["runs"])
    return info


def main(folder):
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        work = Path(temp).resolve()
        base = work / "power-base.jsonl"
        with base.open("w") as stream:
            for race in engine_races(reference()):
                stream.write(json.dumps(race) + "\n")
        stage = work / "evidence"
        stage.mkdir()
        record = dict(manifests=SOURCE_MANIFESTS, power_base_sha256=study.digest(base), scenarios={})
        for arm in SCENARIOS:
            for eligible in ((False, True) if arm in ("refresh", "recent") else (False,)):
                key = arm + ("-eligible" if eligible else "")
                print("power", key, flush=True)
                result = run_one(base, arm, eligible, work)
                record["scenarios"][key] = result
                print(key, result["pass_rate"], flush=True)
        (stage / "power.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
        study.publish_dir(stage, folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    main(parser.parse_args().out)
