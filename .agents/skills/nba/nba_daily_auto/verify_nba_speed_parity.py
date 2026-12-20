#!/usr/bin/env python3
"""Compare old vs new NBA ledger evaluation and forward tracker on a scratch data copy.

Strictly read-only against production roots: refuses to run if ``--scratch-root``
points inside ``~/WongChoiData`` or ``~/wongchoi-scheduler``. Runs each revision
(old, new-cold, new-warm) in an isolated subprocess with its own output/board
directory, records wall-clock and optional cProfile hotspots, and verifies
bit-for-bit SHA-256 parity across all outputs (proving that any excluded field
is exclusively a valid run-window ISO timestamp).

Example usage::

    python3 .agents/skills/nba/nba_daily_auto/verify_nba_speed_parity.py \\
        --old-repo /tmp/wc-origin-main \\
        --new-repo /private/tmp/wc-claude-nba-speed \\
        --ledger-root "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-speed/NBA_Market_Eval" \\
        --analysis-root "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-speed/Wong Choi NBA Analysis" \\
        --work-dir "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-speed/verify_run" \\
        --profile
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROVEN_TIMESTAMP_KEYS = frozenset({"generated_at", "evaluated_at", "updated_at", "observed_at"})

_WORKER_CODE = textwrap.dedent(r"""
    import cProfile
    import io
    import json
    import os
    import pstats
    import sys
    import time
    from pathlib import Path

    cfg = json.loads(sys.argv[1])
    repo = Path(cfg["repo"]).resolve()
    ledger_root = Path(cfg["ledger_root"]).resolve()
    analysis_root = Path(cfg["analysis_root"]).resolve()
    reports_dir = Path(cfg["reports_dir"]).resolve()
    board_dir = Path(cfg["board_dir"]).resolve()
    control_dir = Path(cfg["control_dir"]).resolve()
    out_dir = Path(cfg["out_dir"]).resolve()
    do_profile = bool(cfg["profile"])
    run_tracker = bool(cfg["run_tracker"])

    os.environ["WONGCHOI_NBA_MARKET_LEDGER_ROOT"] = str(ledger_root)
    os.environ["WONGCHOI_NBA_DATA_ROOT"] = str(analysis_root)
    os.environ["WC_FORWARD_BOARD_ROOT"] = str(board_dir)
    os.environ["WONGCHOI_CONTROL_STATE_ROOT"] = str(control_dir)

    auto_dir = repo / ".agents" / "skills" / "nba" / "nba_daily_auto"
    nba_dir = repo / ".agents" / "skills" / "nba"
    backend_dir = repo / "Horse_Racing_Dashboard" / "backend"
    for p in (str(repo), str(nba_dir), str(auto_dir), str(backend_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)

    import nba_market_ledger as ledger_mod
    import nba_forward_tracker as tracker_mod

    # Isolate any legacy hardcoded REPORTS paths in untouched frozen evaluators.
    orig_load = tracker_mod._load
    def isolated_load(script: str):
        mod = orig_load(script)
        if hasattr(mod, "REPORTS"):
            mod.REPORTS = reports_dir
        if hasattr(mod, "LEDGER"):
            mod.LEDGER = ledger_root / "ledger"
        if hasattr(mod, "ROOT"):
            mod.ROOT = analysis_root
        return mod

    # Keep tracker_mod._load monkeypatched in-place while preserving loader is _load check
    # for the grouped disagree path.
    tracker_mod._load = isolated_load
    # Never spawn async registered-arm background worker during parity verification.
    tracker_mod._registered_cached_and_start = lambda *a, **k: []

    def run_timed(fn):
        prof = cProfile.Profile() if do_profile else None
        t0 = time.perf_counter()
        if prof:
            prof.enable()
        value = fn()
        if prof:
            prof.disable()
        elapsed = time.perf_counter() - t0
        top = ""
        if prof:
            buf = io.StringIO()
            pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(20)
            top = buf.getvalue()
        return value, elapsed, top

    eval_report, eval_s, eval_prof = run_timed(lambda: ledger_mod.evaluate(root=ledger_root))
    out_dir.mkdir(parents=True, exist_ok=True)
    eval_path = out_dir / "evaluation_latest.json"
    eval_path.write_text(
        json.dumps(eval_report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    tracker_s = None
    tracker_prof = ""
    notifications = []
    if run_tracker:
        reports_dir.mkdir(parents=True, exist_ok=True)
        board_dir.mkdir(parents=True, exist_ok=True)
        receipt = {}
        tracker_report, tracker_s, tracker_prof = run_timed(
            lambda: tracker_mod.check(
                ledger=ledger_root / "ledger",
                analysis=analysis_root,
                reports=reports_dir,
                notify=lambda key, msg: notifications.append({"key": key, "msg": msg}),
                loader=tracker_mod._load,
                receipt=receipt,
            )
        )
        (out_dir / "forward_report.json").write_text(
            json.dumps(tracker_report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (out_dir / "forward_summary.txt").write_text(
            tracker_mod.summary_line(tracker_report) + "\n", encoding="utf-8"
        )
        (out_dir / "forward_notifications.json").write_text(
            json.dumps(notifications, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (out_dir / "forward_receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    summary = {
        "eval_seconds": round(eval_s, 3),
        "tracker_seconds": round(tracker_s, 3) if tracker_s is not None else None,
        "eval_profile": eval_prof,
        "tracker_profile": tracker_prof,
    }
    print(json.dumps(summary, ensure_ascii=False))
""")


def _assert_not_production(path: Path) -> None:
    resolved = path.resolve()
    home = Path.home().resolve()
    forbidden = (home / "WongChoiData", home / "wongchoi-scheduler")
    for base in forbidden:
        if resolved == base or base in resolved.parents:
            raise SystemExit(f"REFUSED: {resolved} is inside production path {base}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_run_window_iso(value: Any, started: datetime, finished: datetime) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        return False
    ts = parsed.astimezone(timezone.utc)
    return started <= ts <= finished


def _diff_json(a: Any, b: Any, path: str = "$") -> list[tuple[str, Any, Any]]:
    if type(a) is not type(b):
        return [(path, a, b)]
    if isinstance(a, dict):
        diffs = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                diffs.append((f"{path}.{k}", a.get(k, "<MISSING>"), b.get(k, "<MISSING>")))
            else:
                diffs.extend(_diff_json(a[k], b[k], f"{path}.{k}"))
        return diffs
    if isinstance(a, list):
        if len(a) != len(b):
            return [(f"{path}[len]", len(a), len(b))]
        diffs = []
        for i, (va, vb) in enumerate(zip(a, b)):
            diffs.extend(_diff_json(va, vb, f"{path}[{i}]"))
        return diffs
    return [] if a == b else [(path, a, b)]


def _strip_proven_timestamps(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_proven_timestamps(v) for k, v in obj.items() if k not in PROVEN_TIMESTAMP_KEYS}
    if isinstance(obj, list):
        return [_strip_proven_timestamps(v) for v in obj]
    return obj


def compare_file(
    label: str, path_a: Path, path_b: Path, started: datetime, finished: datetime
) -> dict[str, Any]:
    raw_a = path_a.read_bytes()
    raw_b = path_b.read_bytes()
    sha_a, sha_b = _sha256_bytes(raw_a), _sha256_bytes(raw_b)
    if sha_a == sha_b:
        return {"file": label, "exact_sha256_match": True, "sha256": sha_a, "timestamp_diffs": []}
    if path_a.suffix != ".json":
        return {
            "file": label,
            "exact_sha256_match": False,
            "sha256_a": sha_a,
            "sha256_b": sha_b,
            "error": "non_json_bytes_mismatch",
        }
    doc_a = json.loads(raw_a.decode("utf-8"))
    doc_b = json.loads(raw_b.decode("utf-8"))
    diffs = _diff_json(doc_a, doc_b)
    bad = []
    ts_only = []
    for key_path, va, vb in diffs:
        leaf = key_path.rsplit(".", 1)[-1]
        if (leaf in PROVEN_TIMESTAMP_KEYS
                and _is_run_window_iso(va, started, finished)
                and _is_run_window_iso(vb, started, finished)):
            ts_only.append(key_path)
        else:
            bad.append({"path": key_path, "old": va, "new": vb})
    norm_a = json.dumps(_strip_proven_timestamps(doc_a), ensure_ascii=False, sort_keys=True).encode("utf-8")
    norm_b = json.dumps(_strip_proven_timestamps(doc_b), ensure_ascii=False, sort_keys=True).encode("utf-8")
    norm_sha_a, norm_sha_b = _sha256_bytes(norm_a), _sha256_bytes(norm_b)
    ok = not bad and norm_sha_a == norm_sha_b
    return {
        "file": label,
        "exact_sha256_match": False,
        "normalized_sha256_match": ok,
        "normalized_sha256": norm_sha_a if ok else None,
        "timestamp_diffs": ts_only,
        "unexpected_diffs": bad[:20],
    }


def _run_stage(
    name: str,
    *,
    repo: Path,
    ledger_root: Path,
    analysis_root: Path,
    stage_dir: Path,
    profile: bool,
    run_tracker: bool,
) -> dict[str, Any]:
    out_dir = stage_dir / "out"
    reports_dir = stage_dir / "reports"
    board_dir = stage_dir / "board"
    control_dir = stage_dir / "control"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    out_dir.mkdir(parents=True)
    # Seed reports dir with any existing frozen result files from the scratch ledger root.
    src_reports = ledger_root / "reports"
    if src_reports.is_dir():
        shutil.copytree(src_reports, reports_dir)
    else:
        reports_dir.mkdir(parents=True)
    cfg = {
        "repo": str(repo),
        "ledger_root": str(ledger_root),
        "analysis_root": str(analysis_root),
        "reports_dir": str(reports_dir),
        "board_dir": str(board_dir),
        "control_dir": str(control_dir),
        "out_dir": str(out_dir),
        "profile": profile,
        "run_tracker": run_tracker,
    }
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [sys.executable, "-c", _WORKER_CODE, json.dumps(cfg)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"stage {name} failed (exit {proc.returncode}):\n{proc.stderr[-2000:]}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--old-repo", type=Path, required=True)
    ap.add_argument("--new-repo", type=Path, required=True)
    ap.add_argument("--ledger-root", type=Path, required=True)
    ap.add_argument("--analysis-root", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--profile", action="store_true")
    ap.add_argument("--skip-tracker", action="store_true")
    args = ap.parse_args(argv)

    for p in (args.ledger_root, args.analysis_root, args.work_dir):
        _assert_not_production(p)

    # Remove any prior new-cache before cold measurement.
    cache_dir = args.ledger_root / "cache"
    if cache_dir.exists():
        shutil.rmtree(cache_dir)

    started = datetime.now(timezone.utc)
    run_tracker = not args.skip_tracker
    old_stats = _run_stage(
        "old", repo=args.old_repo, ledger_root=args.ledger_root, analysis_root=args.analysis_root,
        stage_dir=args.work_dir / "old", profile=args.profile, run_tracker=run_tracker,
    )
    cold_stats = _run_stage(
        "new_cold", repo=args.new_repo, ledger_root=args.ledger_root, analysis_root=args.analysis_root,
        stage_dir=args.work_dir / "new_cold", profile=args.profile, run_tracker=run_tracker,
    )
    warm_stats = _run_stage(
        "new_warm", repo=args.new_repo, ledger_root=args.ledger_root, analysis_root=args.analysis_root,
        stage_dir=args.work_dir / "new_warm", profile=args.profile, run_tracker=run_tracker,
    )
    finished = datetime.now(timezone.utc)

    files_to_compare = [("out/evaluation_latest.json", "out/evaluation_latest.json")]
    if run_tracker:
        files_to_compare.extend([
            ("out/forward_report.json", "out/forward_report.json"),
            ("out/forward_summary.txt", "out/forward_summary.txt"),
            ("out/forward_notifications.json", "out/forward_notifications.json"),
            ("out/forward_receipt.json", "out/forward_receipt.json"),
            ("board/nba.json", "board/nba.json"),
        ])
        report_names = sorted({
            p.name
            for stage in ("old", "new_cold", "new_warm")
            if (args.work_dir / stage / "reports").is_dir()
            for p in (args.work_dir / stage / "reports").glob("*.json")
            if not p.name.endswith("-cache.json")
        })
        for name in report_names:
            files_to_compare.append((f"reports/{name}", f"reports/{name}"))

    comparisons = {}
    all_ok = True
    for target_name in ("new_cold", "new_warm"):
        comparisons[target_name] = []
        for label, rel in files_to_compare:
            pa = args.work_dir / "old" / rel
            pb = args.work_dir / target_name / rel
            if not pa.exists() and not pb.exists():
                continue
            if not pa.exists() or not pb.exists():
                comparisons[target_name].append({"file": label, "error": "file_presence_mismatch"})
                all_ok = False
                continue
            res = compare_file(label, pa, pb, started, finished)
            comparisons[target_name].append(res)
            if not (res.get("exact_sha256_match") or res.get("normalized_sha256_match")):
                all_ok = False

    report = {
        "ok": all_ok,
        "timings_seconds": {
            "old": {"eval": old_stats["eval_seconds"], "tracker": old_stats["tracker_seconds"]},
            "new_cold": {"eval": cold_stats["eval_seconds"], "tracker": cold_stats["tracker_seconds"]},
            "new_warm": {"eval": warm_stats["eval_seconds"], "tracker": warm_stats["tracker_seconds"]},
        },
        "comparisons": comparisons,
    }
    if args.profile:
        report["profiles"] = {
            "old": {"eval": old_stats["eval_profile"], "tracker": old_stats["tracker_profile"]},
            "new_warm": {"eval": warm_stats["eval_profile"], "tracker": warm_stats["tracker_profile"]},
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
