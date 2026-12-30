"""Bind a successful HKJC dashboard publication to its prediction snapshot."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .control import _atomic_json
from .reliability import _aware, _read

RECEIPTS = "Prediction_Deployments"
_MODES = ("prerace", "lineup", "recovery", "startup")


def record_deployment(meeting: Path, snapshot: Path | None) -> None:
    """Called under the publication lock, after upload succeeds. Direct runs may lack a seal."""
    at = datetime.now(timezone.utc)
    relative = str(snapshot.relative_to(meeting)) if snapshot and snapshot.parent.parent == meeting else None
    try:
        _atomic_json(meeting / RECEIPTS / f"{at:%Y%m%dT%H%M%S.%fZ}.json", {
            "meeting": meeting.name, "snapshot": relative,
            "deployed_at": at.isoformat(),
        })
    except OSError as exc:
        print(f"⚠️ {meeting.name} 已部署，部署紀錄寫入失敗：{exc}", file=sys.stderr)


def _run_deployments(path, meeting):
    run = _read(path) or {}
    if run.get("domain") != "hkjc" or run.get("state") != "succeeded" or run.get("mode") not in _MODES:
        return
    operations = run.get("operations")
    if not isinstance(operations, list):
        return
    for op in operations:
        if not isinstance(op, dict) or op.get("status") != "succeeded":
            continue
        detail = op.get("detail")
        if not isinstance(detail, dict) or detail.get("exit_code") != 0:
            continue
        src = detail.get("source_payload")
        if (not isinstance(src, dict) or src.get("status") != "succeeded" or src.get("exit_code") != 0
                or src.get("meeting") != meeting.name.replace("_", "|", 1)
                or src.get("mode") != run["mode"] or not isinstance(src.get("snapshot"), str)):
            continue
        snapshot = Path(src["snapshot"])
        if snapshot.parent.parent != meeting:
            continue
        steps = src.get("steps", [])
        if not isinstance(steps, list):
            continue
        uploads = [s for s in steps if isinstance(s, dict) and s.get("name") == "deploy"]
        completed = _aware(str(op.get("at") or run.get("completed_at") or ""))
        ended = _aware(str(run.get("completed_at") or ""))
        started = _aware(str(run.get("started_at") or ""))
        if not completed or (ended and ended < completed) or (started and completed < started):
            continue
        if not uploads:  # Legacy run completion is an upper bound on deployment time.
            yield completed, str(snapshot.relative_to(meeting)), "執行完成"
        elif len(uploads) == 1 and uploads[0].get("result") in (None, "complete", "ok"):
            at = _aware(str(uploads[0].get("finished_at") or ""))
            began = _aware(str(uploads[0].get("started_at") or ""))
            if at and at <= completed and (not began or began <= at) and (not started or started <= at):
                yield at, str(snapshot.relative_to(meeting)), "部署完成"


def last_prerace_deployment(meeting, earliest, post):
    from wongchoi_paths import control_state_root

    events = []
    for path in (meeting / RECEIPTS).glob("*.json"):
        row = _read(path) or {}
        at = _aware(str(row.get("deployed_at") or ""))
        if row.get("meeting") == meeting.name and at and earliest <= at < post:
            events.append((at, row.get("snapshot"), "部署完成"))

    # Run folders use scheduler slot dates. Include adjacent dates across time zones.
    runs = control_state_root() / "runs" / "hkjc"
    begin = (earliest.date() - timedelta(days=1)).isoformat()
    end = (post.date() + timedelta(days=1)).isoformat()
    for day in runs.glob("????-??-??"):
        if begin <= day.name <= end:
            for mode in _MODES:
                for path in (day / mode).glob("*/attempt-*.json"):
                    events.extend(e for e in _run_deployments(path, meeting) if earliest <= e[0] < post)
    if events:
        last = max(at for at, _, _ in events)
        latest = [e for e in events if e[0] == last]
        if all(e[1] == latest[0][1] for e in latest):
            return latest[0]
    return None
