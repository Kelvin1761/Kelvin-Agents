"""Read-only proof that installed macOS automation runs approved checkouts."""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import subprocess
from xml.parsers.expat import ExpatError
from pathlib import Path
from typing import Any, Mapping


RUNTIME_SCHEMA = "wong-choi-runtime-launchd/v1"
DOMAIN_LABELS: dict[str, dict[str, tuple[str, ...]]] = {
    "au": {
        "com.antigravity.au-wong-choi.bot": (
            ".agents/skills/au_racing/au_daily_auto/run_au_auxiliary.sh",
        ),
        "com.antigravity.au-wong-choi.boot-recovery": (
            ".agents/skills/au_racing/au_daily_auto/run_au_auxiliary.sh",
        ),
        "com.antigravity.au-wong-choi.evening-analyse": (
            ".agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh",
        ),
        "com.antigravity.au-wong-choi.evening": (
            ".agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh",
        ),
        "com.antigravity.au-wong-choi.healthcheck": (
            ".agents/skills/au_racing/au_daily_auto/run_au_auxiliary.sh",
        ),
        "com.antigravity.au-wong-choi.morning": (
            ".agents/skills/au_racing/au_daily_auto/run_au_daily_schedule.sh",
        ),
    },
    "hkjc": {
        label: (
            ".agents/skills/hkjc_racing/hkjc_daily_auto/"
            "run_hkjc_daily_schedule.sh",
        )
        for label in (
            "com.antigravity.hkjc-wong-choi.intraday",
            "com.antigravity.hkjc-wong-choi.lineup",
            "com.antigravity.hkjc-wong-choi.live",
            "com.antigravity.hkjc-wong-choi.postrace",
            "com.antigravity.hkjc-wong-choi.prerace",
            "com.antigravity.hkjc-wong-choi.recovery",
            "com.antigravity.hkjc-wong-choi.startup",
            "com.antigravity.hkjc-wong-choi.watch",
            "com.antigravity.hkjc-wong-choi.weekly",
        )
    },
    "nba": {
        "com.antigravity.nba-wong-choi.bet-return": (
            ".agents/skills/nba/nba_daily_auto/run_nba_bet_return.sh",
        ),
        **{label: (
            ".agents/skills/nba/nba_daily_auto/run_nba_daily_schedule.sh",
        )
        for label in (
            "com.antigravity.nba-wong-choi.final-refresh",
            "com.antigravity.nba-wong-choi.health",
            "com.antigravity.nba-wong-choi.postgame",
            "com.antigravity.nba-wong-choi.production",
            "com.antigravity.nba-wong-choi.startup",
            "com.antigravity.nba-wong-choi.warmup",
            "com.antigravity.nba-wong-choi.warmup-retry",
        )},
    },
    "tennis": {
        "com.antigravity.tennis-wong-choi.card": (
            "tennis-wong-choi/scripts/run_tennis_daily_schedule.sh",
        ),
        "com.antigravity.tennis-wong-choi.daily": (
            "tennis-wong-choi/scripts/run_tennis_daily_schedule.sh",
        ),
        "com.antigravity.tennis-wong-choi.recovery": (
            "tennis-wong-choi/scripts/tennis_card_recovery.py",
        ),
        "com.antigravity.tennis-wong-choi.preclose": (
            "tennis-wong-choi/scripts/tennis_preclose_refresh.py",
        ),
        "com.antigravity.tennis-wong-choi.night": (
            "tennis-wong-choi/scripts/tennis_daily_schedule.py",
        ),
        "com.antigravity.tennis-wong-choi.settle": (
            "tennis-wong-choi/scripts/tennis_settle_tick.py",
        ),
        "com.antigravity.tennis-wong-choi.betfair": (
            "tennis-wong-choi/scripts/tennis_betfair_tick.py",
        ),
    },
}
CENTRAL_LABELS = {
    "com.antigravity.central-wong-choi.research-review": (
        ".agents/skills/central_wong_choi/scripts/run_central_research_review.sh",
    ),
    "com.antigravity.central-wong-choi.durability": (
        ".agents/skills/central_wong_choi/scripts/"
        "run_central_daily_maintenance.sh",
    )
}


# 獨立安裝（唔經 install_production_runtime.sh），所以刻意唔放入 DOMAIN_LABELS／CENTRAL_LABELS：
# 嗰兩個係 cutover 嘅硬 gate，加入去會令 release 啟動因為一個獨立 job 冇裝而 rollback。
# 健康檢查（健康.sh）逐個核 plist 喺唔喺度；載入同輸出新鮮度由原有 launchd 迴圈＋job_freshness 負責。
REQUIRED_AUXILIARY_LABELS: tuple[str, ...] = (
    "com.antigravity.central-wong-choi.offsite-backup",
    "com.antigravity.central-wong-choi.self-repair",
    "com.antigravity.central-wong-choi.data-health",
    "com.antigravity.au-wong-choi.betfair-snapshot",
    "com.antigravity.au-wong-choi.betfair-settle",
)


PAUSED_DIRNAME = "paused-launchd"
OK_STATUSES = frozenset({"aligned", "paused"})


def paused_launchd_labels(control_state_root: Path | None = None, *, strict: bool = False) -> frozenset[str]:
    """Labels Kelvin paused by parking their plist in ``<control>/paused-launchd``.

    A paused job must stay uninstalled; runtime checks report it as ``paused``
    rather than ``missing`` (AGENTS.md research-review pause, 2026-11-25).
    """
    root = control_state_root or Path(
        os.environ.get("WC_PAUSED_LAUNCHD_ROOT")
        or os.environ.get("WONGCHOI_CONTROL_STATE_ROOT")
        or Path.home() / "WongChoiData" / "WongChoiControl"
    )
    folder = Path(root).expanduser() / PAUSED_DIRNAME
    try:
        names = [entry.name for entry in folder.iterdir() if entry.is_file()]
    except FileNotFoundError:
        return frozenset()
    except OSError:
        if strict:
            raise
        return frozenset()
    return frozenset(name[: -len(".plist")] for name in names if name.endswith(".plist"))


def missing_plists(
    launch_agents_root: Path | None = None, *, paused: frozenset[str] | None = None
) -> list[str]:
    """應裝清單（同 cutover 對數用嗰份）入面，plist 唔見咗而又唔係刻意暫停嘅 label。

    健康檢查以前淨係遍歷「仲喺度」嘅 plist，誤刪或者換機漏裝就冇人知。
    """
    agents = launch_agents_root or Path.home() / "Library" / "LaunchAgents"
    paused = paused_launchd_labels() if paused is None else paused
    required = [label for labels in (*DOMAIN_LABELS.values(), CENTRAL_LABELS) for label in labels]
    return [label for label in required
            if label not in paused and not (agents / f"{label}.plist").exists()]


def _load_plist(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        with path.open("rb") as handle:
            value = plistlib.load(handle)
    except ExpatError as exc:
        # launchd/plutil accept a few legacy plist comments that Python's
        # strict XML parser rejects (notably `--` inside comments).  The
        # installed job is the authority, so use Apple's read-only parser as
        # a fallback before calling the plist invalid.
        try:
            converted = subprocess.run(
                ["/usr/bin/plutil", "-convert", "json", "-o", "-", str(path)],
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            value = json.loads(converted.stdout) if converted.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            value = None
        if not isinstance(value, dict):
            return None, f"{type(exc).__name__}: {exc}"
    except (OSError, plistlib.InvalidFileException) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if not isinstance(value, dict):
        return None, "plist root is not a dictionary"
    return value, None


def _loaded(label: str) -> bool:
    try:
        result = subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _label_status(
    launch_agents_root: Path,
    *,
    label: str,
    expected_root: Path,
    relative_paths: tuple[str, ...],
    probe_loaded: bool,
    allow_unloaded: bool,
    paused: bool = False,
) -> dict[str, Any]:
    plist_path = launch_agents_root / f"{label}.plist"
    if paused:
        installed = plist_path.exists() or plist_path.is_symlink()
        loaded = _loaded(label) if probe_loaded else None
        return {
            "label": label,
            "status": "paused_but_installed" if installed or loaded else "paused",
            "plist": str(plist_path),
            "loaded": loaded,
            "paused": True,
        }
    payload, error = _load_plist(plist_path)
    if payload is None:
        return {
            "label": label,
            "status": "missing" if not plist_path.exists() else "invalid",
            "plist": str(plist_path),
            "error": error,
        }
    arguments = [str(value) for value in payload.get("ProgramArguments") or []]
    working = str(payload.get("WorkingDirectory") or "")
    actual = set(arguments + ([working] if working else []))
    expected = [str(expected_root / relative) for relative in relative_paths]
    mismatches = [path for path in expected if path not in actual]
    is_loaded = _loaded(label) if probe_loaded else None
    status = (
        "misaligned"
        if mismatches
        else "unloaded"
        if probe_loaded and not is_loaded and not allow_unloaded
        else "aligned"
    )
    return {
        "label": label,
        "status": status,
        "plist": str(plist_path),
        "loaded": is_loaded,
        "unloaded_allowed": bool(probe_loaded and not is_loaded and allow_unloaded),
        "expected_paths": expected,
        "program_arguments": arguments,
        "working_directory": working or None,
        "mismatches": mismatches,
    }


def required_auxiliary_status(
    launch_agents_root: Path | None = None,
    *,
    paused_labels: frozenset[str] | None = None,
) -> list[dict[str, str]]:
    """Each required auxiliary job: installed / missing / invalid / paused (never mutates)."""
    paused = paused_launchd_labels() if paused_labels is None else paused_labels
    agents = Path(launch_agents_root or Path.home() / "Library" / "LaunchAgents").expanduser()
    out = []
    for label in REQUIRED_AUXILIARY_LABELS:
        path = agents / f"{label}.plist"
        if label in paused:
            status = "paused"
        elif not path.exists():
            status = "missing"
        else:
            status = "installed" if _load_plist(path)[0] is not None else "invalid"
        out.append({"label": label, "status": status, "plist": str(path)})
    return out


def collect_runtime_alignment(
    production_roots: Mapping[str, Path],
    *,
    control_root: Path,
    launch_agents_root: Path | None = None,
    probe_loaded: bool = True,
    allow_unloaded_labels: frozenset[str] = frozenset(),
    paused_labels: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Compare installed launchd code paths with configured production roots."""
    paused = paused_launchd_labels() if paused_labels is None else paused_labels
    agents = (
        launch_agents_root.expanduser().resolve()
        if launch_agents_root is not None
        else Path.home() / "Library" / "LaunchAgents"
    )
    domains: dict[str, Any] = {}
    attention: list[str] = []
    for domain, labels in DOMAIN_LABELS.items():
        configured = production_roots.get(domain)
        if configured is None:
            domains[domain] = {"status": "not_configured", "labels": []}
            attention.append(f"runtime_root_not_configured:{domain}")
            continue
        expected_root = Path(configured).expanduser().resolve()
        entries = [
            _label_status(
                agents,
                label=label,
                expected_root=expected_root,
                relative_paths=relative,
                probe_loaded=probe_loaded,
                allow_unloaded=label in allow_unloaded_labels,
                paused=label in paused,
            )
            for label, relative in labels.items()
        ]
        status = (
            "aligned"
            if entries and all(item["status"] in OK_STATUSES for item in entries)
            else "attention"
        )
        domains[domain] = {
            "status": status,
            "production_root": str(expected_root),
            "labels": entries,
        }
        if status != "aligned":
            attention.append(f"runtime_launchd_not_aligned:{domain}")

    control = Path(control_root).expanduser().resolve()
    central_entries = [
        _label_status(
            agents,
            label=label,
            expected_root=control,
            relative_paths=relative,
            probe_loaded=probe_loaded,
            allow_unloaded=label in allow_unloaded_labels,
            paused=label in paused,
        )
        for label, relative in CENTRAL_LABELS.items()
    ]
    central_status = (
        "aligned"
        if central_entries
        and all(item["status"] in OK_STATUSES for item in central_entries)
        else "attention"
    )
    if central_status != "aligned":
        attention.append("runtime_launchd_not_aligned:central")
    return {
        "schema_version": RUNTIME_SCHEMA,
        "status": "aligned" if not attention else "attention",
        "launch_agents_root": str(agents),
        "domains": domains,
        "central": {"status": central_status, "labels": central_entries},
        "attention": attention,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path)
    parser.add_argument("--missing", action="store_true", help="淨係列出唔見咗嘅必要 plist（健康.sh 用）")
    parser.add_argument("--production-root", type=Path)
    parser.add_argument("--launch-agents-root", type=Path)
    parser.add_argument("--no-probe", action="store_true")
    parser.add_argument("--allow-unloaded-label", action="append", default=[])
    args = parser.parse_args(argv)
    if args.missing:
        print("\n".join(missing_plists(args.launch_agents_root)))
        return 0
    if args.repo_root is None:
        parser.error("--repo-root is required")
    root = (args.production_root or args.repo_root).expanduser().resolve()
    payload = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=args.repo_root,
        launch_agents_root=args.launch_agents_root,
        probe_loaded=not args.no_probe,
        allow_unloaded_labels=frozenset(args.allow_unloaded_label),
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["status"] == "aligned" else 1


if __name__ == "__main__":
    raise SystemExit(main())
