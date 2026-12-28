#!/usr/bin/env python3
"""試上線撤回監察：T1（試閘名次比例）、T2（試閘備戰密度＋日數）、S1（人造地）。

設計同 `au_lpos_live_forward.py` 一樣：只讀開跑前封存快照，用 `python_auto.prep_candidate_details`
入面該臂實際寫低嘅 `impact` 計反事實：
  cand = ability_score（有開該臂）
  base = ability_score - impact（冇開該臂）
收齊 `target_races` 場而且 `target_days` 賽日之後，用 `au_logloss_ruler` v2 判一次並凍結。
永遠唔會自動改模型；撤唔撤回由 Kelvin 決定。

用法：
  python3 au_dimpit_rollback_forward.py --arm T1 --output <status.json> [--start 2026-12-28]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[2]
REPO = SKILLS.parents[1]
for p in (HERE, SKILLS / "shared_racing", SKILLS / "shared_racing/scripts",
          SKILLS / "shared_racing/race_reflector/scripts", REPO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from au_lpos_live_forward import join_results  # noqa: E402
import au_logloss_ruler as L  # noqa: E402


@dataclass(frozen=True)
class RollbackArm:
    arm: str
    chip_key: str
    env: str
    experiment: str
    target_races: int = 1000
    target_days: int = 20


ARMS: dict[str, RollbackArm] = {
    "T1": RollbackArm("T1", "cand_trial_place_frac", "WC_AU_TRIAL_PLACE_FRAC_CAND", "EXP-20261227-01-T1"),
    "T2": RollbackArm("T2", "cand_trial_recency", "WC_AU_TRIAL_RECENCY_CAND", "EXP-20261227-01-T2"),
    "S1": RollbackArm("S1", "cand_synth", "WC_AU_SYNTH_CAND", "EXP-20261224-25-S1"),
}


def _chip_impact(auto: dict, chip_key: str) -> float:
    details = auto.get("prep_candidate_details")
    if not isinstance(details, dict):
        return 0.0
    total = 0.0
    for group in ("preparation", "track"):
        for chip in details.get(group) or []:
            if isinstance(chip, dict) and chip.get("key") == chip_key:
                val = float(chip.get("impact") or 0.0)
                if math.isfinite(val):
                    total += val
    return total


def collect(root: Path, arm: RollbackArm, start: str) -> list[dict]:
    from corpus_paths import meeting_dirs
    from live_record_exclusions import is_excluded
    from sealed_snapshot import SealedSnapshot
    from unified_reflector_core import select_prerace_snapshot

    races = []
    for meeting in meeting_dirs(root):
        day = meeting.name[:10]
        if day < start or is_excluded("au", meeting.name):
            continue
        snapshot, created, cutoff = select_prerace_snapshot(meeting, "au", required_glob="Race_*_Logic.json")
        if not snapshot or not created or not cutoff or created >= cutoff:
            continue
        sealed = SealedSnapshot(snapshot)
        for name in sealed.names("Race_*_Logic.json"):
            logic = json.loads(sealed.read(name))
            number = int(name.split("_")[1])
            rows = []
            for key, horse in (logic.get("horses") or {}).items():
                if not isinstance(horse, dict) or horse.get("scratched"):
                    continue
                auto = horse.get("python_auto") or {}
                if auto.get("ability_score") is None:
                    rows = []
                    break
                cand = float(auto["ability_score"])
                impact = _chip_impact(auto, arm.chip_key)
                base = cand - impact
                if not (math.isfinite(base) and math.isfinite(cand)):
                    raise ValueError(f"{meeting.name} R{number}: nonfinite score")
                rows.append({
                    "n": int(horse.get("horse_number") or key),
                    "name": horse.get("horse_name", ""),
                    "base": base,
                    "cand": cand,
                    "impact": impact,
                })
            if rows:
                rows.sort(key=lambda r: r["n"])
                races.append({"date": day, "meeting": meeting.name, "meeting_path": meeting, "race": number, "rows": rows})
    return sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"]))


def evaluate(races: list[dict], arm: RollbackArm) -> dict:
    base_races = [{"date": r["date"], "meeting": r["meeting"], "race": r["race"],
                   "rows": [{"n": x["n"], "pos": x["pos"], "ability": x["base"]} for x in r["rows"]]} for r in races]
    cand_races = [{"date": r["date"], "meeting": r["meeting"], "race": r["race"],
                   "rows": [{"n": x["n"], "pos": x["pos"], "ability": x["cand"]} for x in r["rows"]]} for r in races]
    res = L.evaluate(L.eligible(base_races), L.eligible(cand_races), nnull=200, seed=0, version="v2")
    lo = (res.get("dlogloss") or [None, None, None])[1]
    rollback = bool(lo is not None and lo > 0) or (
        res.get("checks", {}).get("auc_guardrail") is False
    )
    return {
        "mode": "rollback",
        "arm": arm.arm,
        "switch": arm.env,
        "ruler_v2": res,
        "rollback_recommended": rollback,
        "note": "細樣本唔推翻大樣本；撤回與否由 Kelvin 決定，永遠唔自動改模型。",
    }


def verdict_path(arm: RollbackArm) -> Path:
    from wongchoi_paths import DATA_ROOT
    return Path(DATA_ROOT) / "WongChoiControl" / "forward_verdicts" / f"{arm.experiment}.json"


def run(root: Path, arm: RollbackArm, output: Path, *, start: str, verdict_file: Path | None = None) -> dict:
    vfile = Path(verdict_file or verdict_path(arm))
    vfile.parent.mkdir(parents=True, exist_ok=True)
    with open(str(vfile) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if vfile.exists():
            frozen = json.loads(vfile.read_text(encoding="utf-8"))
            status = {**frozen["status"], "state": "evaluated", "outcomes_visible": True, "evaluation": frozen["evaluation"]}
        else:
            checked = join_results(collect(root, arm, start))
            included = [r for r in checked if not r.get("excluded_reason")]
            days = len({r["date"] for r in included})
            ready = len(included) >= arm.target_races and days >= arm.target_days
            status = {
                "experiment": arm.experiment,
                "arm": arm.arm,
                "switch": arm.env,
                "start_date": start,
                "target_races": arm.target_races,
                "target_days": arm.target_days,
                "races_collected": len(included),
                "race_days": days,
                "ready": ready,
                "outcomes_visible": False,
                "state": "collecting",
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }
            if ready:
                cohort = included[:arm.target_races]
                evaluation = evaluate(cohort, arm)
                frozen = {"experiment": arm.experiment, "status": status, "evaluation": evaluation}
                fd, tmp = tempfile.mkstemp(dir=vfile.parent, prefix=f".{arm.arm}-verdict-")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(frozen, fh, ensure_ascii=False, indent=1)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.link(tmp, vfile)
                finally:
                    os.unlink(tmp)
                status.update(state="evaluated", outcomes_visible=True, evaluation=evaluation)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=sorted(ARMS), required=True)
    ap.add_argument("--start", required=True, help="試上線開始賽日 YYYY-MM-DD")
    ap.add_argument("--data-root")
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)
    from au_archive_calibrator import ARCHIVE_ROOT
    run(Path(args.data_root or ARCHIVE_ROOT), ARMS[args.arm], Path(args.output), start=args.start)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
