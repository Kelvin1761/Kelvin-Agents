from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parents[2]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

import pytest

from shared_wong_choi.contracts import (  # noqa: E402
    Domain,
    DomainAdapter,
    Operation,
    RunIdentity,
    RunRequest,
    RunState,
)
from shared_wong_choi.control import RunManifest  # noqa: E402
from shared_wong_choi.nba_adapter import NBAAdapter  # noqa: E402


def _request(*, attempt: int = 1, dry_run: bool = False) -> RunRequest:
    return RunRequest(
        identity=RunIdentity(
            Domain.NBA,
            "pregame",
            date(2026, 10, 21),
            "21:00",
            attempt,
        ),
        operation=Operation.PREDICT,
        dry_run=dry_run,
    )


def test_nba_adapter_satisfies_protocol_and_builds_dry_run_command(tmp_path: Path) -> None:
    adapter = NBAAdapter(REPO_ROOT, tmp_path)
    assert isinstance(adapter, DomainAdapter)
    result = adapter.execute(_request(dry_run=True))
    command = result.detail["command"]
    assert result.state is RunState.READY
    assert command[-6:] == [
        "--mode",
        "pregame",
        "--date",
        "2026-10-21",
        "--freshness-role",
        "production",
    ]
    assert not (tmp_path / "runs").exists()


def test_nba_adapter_writes_success_manifest_and_deduplicates(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"status": "complete", "target_date": "2026-10-21"}) + "\n",
            stderr="",
        )

    adapter = NBAAdapter(REPO_ROOT, tmp_path, runner=runner)
    first = adapter.execute(_request())
    second = adapter.execute(_request())

    assert first.state is RunState.SUCCEEDED
    assert second.state is RunState.SUCCEEDED
    assert second.status == "duplicate_skipped"
    assert len(calls) == 1
    manifest = RunManifest.load(Path(first.artifacts[0]))
    assert manifest.state is RunState.SUCCEEDED
    assert manifest.payload["operations"][0]["operation"] == "predict"


def test_nba_adapter_records_temporary_exit_as_partial(tmp_path: Path) -> None:
    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            75,
            stdout=json.dumps({"status": "temporary_failure", "error": "odds unavailable"}) + "\n",
            stderr="",
        )

    result = NBAAdapter(REPO_ROOT, tmp_path, runner=runner).execute(_request())
    assert result.state is RunState.PARTIAL
    assert RunManifest.load(Path(result.artifacts[0])).payload["warnings"] == [
        "odds unavailable", "temporary_failure"
    ]


def test_nba_adapter_fails_closed_when_exit_zero_has_unknown_status(tmp_path: Path) -> None:
    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout='{"status":"probably_fine"}\n', stderr="")

    result = NBAAdapter(REPO_ROOT, tmp_path, runner=runner).execute(_request())
    manifest = RunManifest.load(Path(result.artifacts[0]))
    assert result.state is RunState.FAILED
    assert "unknown Wong Choi run status" in manifest.payload["errors"][0]


def test_catch_up_slot_2145_is_production_not_unroled(tmp_path: Path) -> None:
    adapter = NBAAdapter(REPO_ROOT, tmp_path)
    request = _request(dry_run=True)
    request = RunRequest(
        identity=RunIdentity(Domain.NBA, "pregame", date(2026, 10, 21), "21:45", 1),
        operation=Operation.PREDICT,
        dry_run=True,
    )
    command = adapter.execute(request).detail["command"]
    assert command[-2:] == ["--freshness-role", "production"]


def test_incremental_postgame_statuses_are_explicit_and_keep_source_detail(tmp_path):
    cases = {'not_due': RunState.DORMANT, 'no_prediction': RunState.DORMANT,
             'updated': RunState.SUCCEEDED, 'unchanged': RunState.SUCCEEDED}
    for status, expected in cases.items():
        def runner(command):
            return subprocess.CompletedProcess(command, 0, json.dumps({'status': status}), '')
        adapter = NBAAdapter(REPO_ROOT, tmp_path / status, runner=runner)
        request = RunRequest(
            identity=RunIdentity(Domain.NBA, 'postgame', date(2026, 10, 26), '09:00'),
            operation=Operation.SETTLE,
        )
        result = adapter.execute(request)
        assert result.state is expected
        manifest = RunManifest.load(Path(result.artifacts[0]))
        assert manifest.payload['operations'][0]['status'] == status
        assert not manifest.payload['errors']


def test_explicit_role_survives_a_custom_slot(tmp_path):
    """I250：手動補跑自訂時段＋明示角色，角色唔可以靜靜跌咗。"""
    request = RunRequest(identity=RunIdentity(Domain.NBA, "pregame", date(2026, 12, 26), "manual-1", 1),
                         operation=Operation.PREDICT, dry_run=True, metadata={"freshness_role": "production"})
    command = NBAAdapter(REPO_ROOT, tmp_path).execute(request).detail["command"]
    assert command[-2:] == ["--freshness-role", "production"]


@pytest.mark.parametrize("slot, role", [("21:00", "warmup"), ("19:00", "production"), ("06:30", "production"), ("manual-1", "auto")])
def test_role_conflict_or_unknown_role_is_refused_before_any_manifest(tmp_path, slot, role):
    request = RunRequest(identity=RunIdentity(Domain.NBA, "pregame", date(2026, 12, 26), slot, 1),
                         operation=Operation.PREDICT, metadata={"freshness_role": role})
    with pytest.raises(ValueError, match="NBA"):
        NBAAdapter(REPO_ROOT, tmp_path).execute(request)
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.parametrize("slot, role, expected", [
    ("manual-1", " production ", "production"),
    ("19:00", "\twarmup\n", "warmup"),
    ("19:00", "", "warmup"),
    ("19:00", "   ", "warmup"),
])
def test_role_whitespace_is_trimmed_and_blank_means_unset(tmp_path, slot, role, expected):
    """I269：角色前後空格唔應該變 unknown；空白當冇指定、跟時段。"""
    request = RunRequest(identity=RunIdentity(Domain.NBA, "pregame", date(2026, 12, 26), slot, 1),
                         operation=Operation.PREDICT, dry_run=True, metadata={"freshness_role": role})
    assert NBAAdapter(REPO_ROOT, tmp_path).execute(request).detail["command"][-2:] == ["--freshness-role", expected]


def test_blank_role_on_a_custom_slot_adds_no_role(tmp_path):
    request = RunRequest(identity=RunIdentity(Domain.NBA, "pregame", date(2026, 12, 26), "manual-1", 1),
                         operation=Operation.PREDICT, dry_run=True, metadata={"freshness_role": "  "})
    assert "--freshness-role" not in NBAAdapter(REPO_ROOT, tmp_path).execute(request).detail["command"]


def test_missing_role_falls_back_to_the_slot(tmp_path):
    request = RunRequest(identity=RunIdentity(Domain.NBA, "pregame", date(2026, 12, 26), "19:00", 1),
                         operation=Operation.PREDICT, dry_run=True, metadata={"freshness_role": None})
    assert NBAAdapter(REPO_ROOT, tmp_path).execute(request).detail["command"][-1] == "warmup"
