#!/usr/bin/env python3
"""Settle frozen HKJC prospective shadows against official results.

Predictions are read only from the immutable pre-race snapshot.  Results are
joined afterwards and can never flow back into scoring.  Reruns upsert the same
meeting/race/profile key, making the ledger deterministic and restart-safe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[5]
SHARED_RACING = PROJECT_ROOT / ".agents" / "skills" / "shared_racing"

for _path in (SHARED_RACING, PROJECT_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from eval_metrics import race_metrics  # noqa: E402
from live_record_exclusions import is_excluded, keep  # noqa: E402
from wongchoi_paths import prediction_snapshot_dir  # noqa: E402


PROFILE_MINIMUMS = {
    "weight_refit_t02": 120,
    "race_shape_v3_hv": 80,
    "race_shape_v3_hv_t02": 80,
    "race_shape_v2_legacy_hv": 20,
    "race_shape_legacy_unbounded": 80,
    "pre_race_draw_context_v2": 80,
    "pre_race_draw_context_v1_generic": 20,
    "incident_reliability": 120,
    "distance_suitability_v2": 300,
}
# Kelvin 決定停收：唔再加新場次，舊紀錄照留（D24，2026-12-29）。
STOPPED_PROFILES = frozenset({"incident_reliability"})
METRICS = (
    "gold",
    "good",
    "champion",
    "top3_capture_at5",
    "competitive_recall_at5",
    "ndcg_at5",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _first_post_time(meeting_dir: Path) -> datetime | None:
    """Same cutoff the reflector grades against (unified_reflector_core.first_post_time)."""
    core_dir = SHARED_RACING / "race_reflector" / "scripts"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    import unified_reflector_core as core

    return core.first_post_time(meeting_dir)


def _prerace_snapshot(meeting_dir: Path, *, prefer_deployed: bool = True) -> tuple[Path, dict[str, Any]]:
    """Last confirmed pre-post deployment, or the latest pre-post snapshot.

    Not simply the latest: HKJC keeps snapshotting after the card starts (a
    Sha Tin day meeting's last one is often from the evening, after every race
    has run).  Grading those as "pre-race" mixed post-start runs into the
    shadow ledger for 12 of 15 meetings (2026-09-06 → 11-11) while the
    reflector graded the same meetings on a pre-race snapshot.  Both now use
    the reflector's cutoff. Missing post time makes the snapshot unverifiable.
    """
    core_dir = SHARED_RACING / "race_reflector" / "scripts"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    import unified_reflector_core as core
    snapshot, _created, post = core.select_prerace_snapshot(
        meeting_dir, "hkjc", names=("Prediction_Snapshots",), required_glob="Race_*_Logic.json",
        prefer_deployed=prefer_deployed)
    if post is None:
        raise RuntimeError("無法核實賽前快照：缺少首場開跑時間")
    if snapshot is None:
        raise RuntimeError(f"no prediction snapshot before first post {post}")
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("immutable_prediction_snapshot") is not True:
        raise RuntimeError("prediction snapshot is not marked immutable")
    expected = {
        str(row.get("name")): str(row.get("sha256"))
        for row in manifest.get("files", [])
        if isinstance(row, dict)
    }
    for logic_path in sorted(manifest_path.parent.glob("Race_*_Logic.json")):
        if expected.get(logic_path.name) != _sha256(logic_path):
            raise RuntimeError(f"snapshot hash mismatch: {logic_path.name}")
    return manifest_path.parent, manifest


def _results_file(meeting_dir: Path) -> Path:
    files = sorted(meeting_dir.glob("*全日賽果.json"))
    if not files:
        raise RuntimeError("official results file missing")
    return files[-1]


def _load_results(path: Path) -> dict[str, dict[int, int]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    races: dict[str, dict[int, int]] = {}
    for race_no, race in payload.items():
        positions: dict[int, int] = {}
        for item in (race or {}).get("results", []):
            try:
                horse = int(item.get("horse_no"))
                position = int(item.get("pos"))
            except (TypeError, ValueError):
                continue
            if horse > 0 and position > 0:
                positions[horse] = position
        if sum(position <= 3 for position in positions.values()) >= 3:
            races[str(race_no)] = positions
    return races


def _ranking(verdict: dict[str, Any]) -> list[int]:
    ranking = verdict.get("ranking") if isinstance(verdict, dict) else None
    if not isinstance(ranking, list):
        return []
    ranked = []
    for item in ranking:
        number = str(item.get("horse_number", "")).strip() if isinstance(item, dict) else ""
        if not number.isdecimal():
            return []  # Dropping a malformed runner would silently change the field.
        ranked.append(int(number))
    return ranked


def _metrics(picks: list[int], actual_pos: dict[int, int]) -> dict[str, float]:
    actual_top3 = {horse for horse, position in actual_pos.items() if position <= 3}
    winner = next((horse for horse, position in actual_pos.items() if position == 1), None)
    canonical = race_metrics(
        picks,
        actual_top3,
        winner=winner,
        actual_pos=actual_pos,
        field_size=len(actual_pos),
    )
    return {
        "gold": float(actual_top3.issubset(set(picks[:4]))),
        "good": float(len(picks) >= 2 and picks[0] in actual_top3 and picks[1] in actual_top3),
        "champion": float(bool(picks) and picks[0] == winner),
        "top3_capture_at5": float(canonical.get("top3_capture_at5") or 0.0),
        "competitive_recall_at5": float(canonical.get("competitive_recall_at5") or 0.0),
        "ndcg_at5": float(canonical.get("ndcg_at5") or 0.0),
    }


def _same_field(mainline, candidate) -> bool:
    if not isinstance(mainline, list) or not isinstance(candidate, list) or not mainline:
        return False
    if any(type(n) is not int or n < 1 for picks in (mainline, candidate) for n in picks):
        return False
    return len(mainline) == len(candidate) == len(set(mainline)) and set(mainline) == set(candidate)


def settle_meeting(meeting_dir: Path) -> list[dict[str, Any]]:
    return _settlement(meeting_dir)[2]


def _settlement(meeting_dir: Path) -> tuple[str | None, set[str], list[dict[str, Any]]]:
    if is_excluded("hkjc", meeting_dir):  # live record invalid (live_record_exclusions.json)
        return None, set(), []
    snapshot_dir, manifest = _prerace_snapshot(meeting_dir)
    result_path = _results_file(meeting_dir)
    results = _load_results(result_path)
    rows: list[dict[str, Any]] = []
    for logic_path in sorted(snapshot_dir.glob("Race_*_Logic.json")):
        logic = json.loads(logic_path.read_text(encoding="utf-8"))
        race_context = logic.get("race_analysis") or {}
        race_no = str(race_context.get("race_number") or "")
        actual_pos = results.get(race_no)
        if not actual_pos:
            continue
        mainline = _ranking(logic.get("python_auto_verdict") or {})
        if not mainline:
            continue
        baseline_metrics = _metrics(mainline, actual_pos)
        for profile, verdict in (logic.get("python_auto_shadow_verdicts") or {}).items():
            if profile not in PROFILE_MINIMUMS or profile in STOPPED_PROFILES:
                continue
            candidate = _ranking(verdict or {})
            if not candidate:
                continue
            if not _same_field(mainline, candidate):
                # 影子漏馬／多馬 = 唔係同一場比較，唔入帳（審計 #8）。
                continue
            candidate_metrics = _metrics(candidate, actual_pos)
            active = any(item.get("applied") is True for item in verdict["ranking"])
            rows.append(
                {
                    "key": f"{meeting_dir.name}::{race_no}::{profile}",
                    "meeting": meeting_dir.name,
                    "race_number": int(race_no),
                    "venue": str(race_context.get("venue") or race_context.get("course") or ""),
                    "track": str(race_context.get("track") or race_context.get("surface") or ""),
                    "profile": profile,
                    "profile_applied": active,
                    "snapshot": snapshot_dir.name,
                    "snapshot_created_at": manifest.get("created_at"),
                    "snapshot_signature": manifest.get("signature"),
                    "results_file": result_path.name,
                    "mainline_picks": mainline,
                    "candidate_picks": candidate,
                    "actual_positions": {str(key): value for key, value in actual_pos.items()},
                    "baseline": baseline_metrics,
                    "candidate": candidate_metrics,
                    "delta": {
                        metric: round(candidate_metrics[metric] - baseline_metrics[metric], 8)
                        for metric in METRICS
                    },
                }
            )
    return snapshot_dir.name, set(results), rows


def _mean(rows: list[dict[str, Any]], section: str, metric: str) -> float:
    return sum(float(row[section][metric]) for row in rows) / len(rows) if rows else 0.0


def _is_happy_valley(row: dict[str, Any]) -> bool:
    text = f"{row.get('venue', '')} {row.get('meeting', '')}"
    return any(token in text for token in ("HV", "HappyValley", "Happy Valley", "跑馬地"))


def _is_sha_tin_turf(row: dict[str, Any]) -> bool:
    text = f"{row.get('venue', '')} {row.get('meeting', '')}"
    track = str(row.get("track", "")).upper()
    is_st = any(token in text for token in ("ST", "ShaTin", "Sha Tin", "沙田"))
    is_awt = any(token in track for token in ("AWT", "ALL WEATHER", "全天候", "泥地"))
    return is_st and bool(track.strip()) and not is_awt


def _is_sha_tin_awt(row: dict[str, Any]) -> bool:
    text = f"{row.get('venue', '')} {row.get('meeting', '')}"
    track = str(row.get("track", "")).upper()
    is_st = any(token in text for token in ("ST", "ShaTin", "Sha Tin", "沙田"))
    return is_st and any(token in track for token in ("AWT", "ALL WEATHER", "全天候", "泥地"))


def _metric_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "races": len(rows),
        "metrics": {
            metric: {
                "baseline": round(_mean(rows, "baseline", metric), 8),
                "candidate": round(_mean(rows, "candidate", metric), 8),
                "delta": round(
                    _mean(rows, "candidate", metric) - _mean(rows, "baseline", metric),
                    8,
                ),
            }
            for metric in METRICS
        },
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    # Rows already written for a meeting later found invalid stay in the ledger
    # for audit, but never count (shared_racing/resources/live_record_exclusions.json).
    rows = [row for row in keep("hkjc", rows) if isinstance(row, dict)
            and _same_field(row.get("mainline_picks"), row.get("candidate_picks"))]
    summary: dict[str, Any] = {}
    for profile, minimum in PROFILE_MINIMUMS.items():
        profile_rows = [row for row in rows if row.get("profile") == profile]
        active_rows = [row for row in profile_rows if row.get("profile_applied") is True]
        if profile in {"race_shape_v3_hv", "race_shape_v3_hv_t02", "race_shape_v2_legacy_hv"}:
            active_rows = [row for row in active_rows if _is_happy_valley(row)]
        metrics = {}
        for metric in METRICS:
            baseline = _mean(active_rows, "baseline", metric)
            candidate = _mean(active_rows, "candidate", metric)
            metrics[metric] = {
                "baseline": round(baseline, 8),
                "candidate": round(candidate, 8),
                "delta": round(candidate - baseline, 8),
            }
        rollback_gate = None
        if profile in {
            "race_shape_legacy_unbounded",
        }:
            gold_net = sum(float(row["delta"]["gold"]) for row in active_rows)
            good_net = sum(float(row["delta"]["good"]) for row in active_rows)
            trigger = (
                len(active_rows) >= minimum
                and gold_net >= 2.0
                and good_net >= 0.0
            ) or (
                len(active_rows) >= minimum
                and good_net >= 2.0
                and gold_net >= 0.0
            )
            rollback_gate = {
                "status": "recommend_rollback" if trigger else "retain_experimental_live",
                "gold_net_races_legacy_minus_live": round(gold_net, 4),
                "good_net_races_legacy_minus_live": round(good_net, 4),
                "rule": "at least 80 active races; legacy gains >=2 Gold or Good with the other primary nonnegative",
                "automatic_activation": False,
            }
        summary[profile] = {
            "races": len(profile_rows),
            "active_races": len(active_rows),
            "minimum_active_races": minimum,
            "status": ("stopped" if profile in STOPPED_PROFILES
                       else "ready_for_locked_review" if len(active_rows) >= minimum else "collecting"),
            "metrics": metrics,
            "promotion_blocked": True,
            "promotion_rule": "Stage-4 v2 review plus paired race bootstrap; never auto-promote",
            "decision_role": (
                "rollback_comparator"
                if profile == "race_shape_v2_legacy_hv"
                else "whole_field_robustness_rollback_comparator"
                if profile == "race_shape_legacy_unbounded"
                else "all_turf_pre_race_draw_candidate"
                if profile == "pre_race_draw_context_v2"
                else "rail_draw_v1_rollback_comparator"
                if profile == "pre_race_draw_context_v1_generic"
                else "candidate"
            ),
            "cohorts": {
                "sha_tin_turf": _metric_summary([row for row in active_rows if _is_sha_tin_turf(row)]),
                "sha_tin_awt": _metric_summary([row for row in active_rows if _is_sha_tin_awt(row)]),
                "happy_valley": _metric_summary([row for row in active_rows if _is_happy_valley(row)]),
            },
            "rollback_gate": rollback_gate,
        }
    return summary


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            temporary = Path(handle.name)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def update_ledger(meeting_dir: Path, ledger_path: Path) -> dict[str, Any]:
    snapshot, settled_races, new_rows = _settlement(meeting_dir)
    if ledger_path.exists():
        payload = json.loads(ledger_path.read_text(encoding="utf-8"))
    else:
        payload = {"schema_version": 1, "rows": []}
    indexed = {}
    for row in payload.get("rows") or []:
        if not isinstance(row, dict) or not row.get("key"):
            continue
        if (snapshot and row.get("meeting") == meeting_dir.name
                and row.get("profile") in PROFILE_MINIMUMS and row["profile"] not in STOPPED_PROFILES):
            # Rebuild races with results. A partial retry can keep the other
            # races only when they came from this same pre-post snapshot.
            if row.get("snapshot") != snapshot or str(row.get("race_number")) in settled_races:
                continue
        indexed[row["key"]] = row
    for row in new_rows:
        indexed[row["key"]] = row
    rows = [indexed[key] for key in sorted(indexed)]
    output = {
        "schema_version": 3,
        "contract": "HKJC_20260929_HV_V3_LIVE_ROLLBACK_AND_WEIGHT_SHADOW",
        "rows": rows,
        "summary": summarize(rows),
    }
    _atomic_write(ledger_path, output)
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("meeting_dir")
    parser.add_argument("--ledger", required=True)
    args = parser.parse_args()
    payload = update_ledger(Path(args.meeting_dir).resolve(), Path(args.ledger).resolve())
    print(json.dumps(payload["summary"], ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
