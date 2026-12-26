from __future__ import annotations

import pytest

import plistlib
import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

import shared_wong_choi.runtime_launchd as runtime_launchd  # noqa: E402
from shared_wong_choi.runtime_launchd import (  # noqa: E402
    CENTRAL_LABELS,
    DOMAIN_LABELS,
    collect_runtime_alignment,
)



@pytest.fixture(autouse=True)
def _isolated_pause_folder(tmp_path, monkeypatch):
    # paused_launchd_labels() defaults to the real control root; keep tests hermetic.
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "no-control"))
    monkeypatch.delenv("WC_PAUSED_LAUNCHD_ROOT", raising=False)

def _write_plist(path: Path, arguments: list[str], working: str | None = None) -> None:
    payload = {"Label": path.stem, "ProgramArguments": arguments}
    if working:
        payload["WorkingDirectory"] = working
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        plistlib.dump(payload, handle)


def _aligned_fixture(agents: Path, root: Path) -> None:
    for labels in (*DOMAIN_LABELS.values(), CENTRAL_LABELS):
        for label, relatives in labels.items():
            _write_plist(
                agents / f"{label}.plist",
                [str(root / relative) for relative in relatives],
            )


def test_runtime_alignment_requires_every_label_on_production_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)

    result = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root,
        launch_agents_root=agents,
        probe_loaded=False,
    )

    assert result["status"] == "aligned"
    assert all(item["status"] == "aligned" for item in result["domains"].values())
    assert result["central"]["status"] == "aligned"


def test_runtime_alignment_exposes_primary_repo_and_missing_labels(
    tmp_path: Path,
) -> None:
    root = tmp_path / "production"
    primary = tmp_path / "primary"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    label = "com.antigravity.nba-wong-choi.health"
    _write_plist(
        agents / f"{label}.plist",
        [
            str(
                primary
                / ".agents/skills/nba/nba_daily_auto/run_nba_daily_schedule.sh"
            )
        ],
    )
    (agents / "com.antigravity.tennis-wong-choi.card.plist").unlink()

    result = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root,
        launch_agents_root=agents,
        probe_loaded=False,
    )

    assert result["status"] == "attention"
    assert result["domains"]["nba"]["status"] == "attention"
    nba = result["domains"]["nba"]["labels"]
    assert next(item for item in nba if item["label"] == label)["status"] == (
        "misaligned"
    )
    assert result["domains"]["tennis"]["status"] == "attention"
    assert "runtime_launchd_not_aligned:nba" in result["attention"]
    assert "runtime_launchd_not_aligned:tennis" in result["attention"]


def test_invalid_installed_plist_is_reported_instead_of_crashing(
    tmp_path: Path,
) -> None:
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    label = "com.antigravity.au-wong-choi.bot"
    (agents / f"{label}.plist").write_text("<plist><broken&></plist>")

    result = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root,
        launch_agents_root=agents,
        probe_loaded=False,
    )

    entry = next(
        item
        for item in result["domains"]["au"]["labels"]
        if item["label"] == label
    )
    assert entry["status"] == "invalid"
    assert entry["error"].startswith("ExpatError:")


def test_only_explicit_handoff_bot_may_be_transiently_unloaded(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    bot = "com.antigravity.au-wong-choi.bot"
    monkeypatch.setattr(runtime_launchd, "_loaded", lambda label: label != bot)

    strict = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root,
        launch_agents_root=agents,
    )
    handoff = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root,
        launch_agents_root=agents,
        allow_unloaded_labels=frozenset({bot}),
    )

    assert strict["status"] == "attention"
    assert handoff["status"] == "aligned"
    entry = next(
        item for item in handoff["domains"]["au"]["labels"] if item["label"] == bot
    )
    assert entry["loaded"] is False
    assert entry["unloaded_allowed"] is True


RESEARCH = "com.antigravity.central-wong-choi.research-review"


def test_paused_label_is_ok_only_while_uninstalled(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    control = tmp_path / "control"
    (control / "paused-launchd").mkdir(parents=True)
    (control / "paused-launchd" / f"{RESEARCH}.plist").write_bytes(b"parked")
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(control))
    assert runtime_launchd.paused_launchd_labels() == frozenset({RESEARCH})

    def run():
        return collect_runtime_alignment(
            {name: root for name in DOMAIN_LABELS},
            control_root=root, launch_agents_root=agents, probe_loaded=False,
        )

    installed = run()
    entry = next(i for i in installed["central"]["labels"] if i["label"] == RESEARCH)
    assert entry["status"] == "paused_but_installed"
    assert installed["status"] == "attention"

    (agents / f"{RESEARCH}.plist").unlink()
    parked = run()
    entry = next(i for i in parked["central"]["labels"] if i["label"] == RESEARCH)
    assert entry["status"] == "paused"
    assert parked["status"] == "aligned"


def test_missing_unpaused_label_still_needs_attention(tmp_path: Path) -> None:
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    (agents / f"{RESEARCH}.plist").unlink()
    result = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root, launch_agents_root=agents, probe_loaded=False,
        paused_labels=frozenset(),
    )
    assert result["central"]["status"] == "attention"


def test_required_auxiliary_jobs_report_missing_invalid_and_paused(tmp_path: Path) -> None:
    agents = tmp_path / "LaunchAgents"
    labels = runtime_launchd.REQUIRED_AUXILIARY_LABELS
    for name in ("offsite-backup", "self-repair", "data-health"):
        assert f"com.antigravity.central-wong-choi.{name}" in labels
    for name in ("betfair-snapshot", "betfair-settle"):
        assert f"com.antigravity.au-wong-choi.{name}" in labels
    offsite, self_repair, data_health, snapshot, settle = labels
    _write_plist(agents / f"{offsite}.plist", ["/bin/zsh", "x.sh"])
    (agents / f"{self_repair}.plist").write_text("<plist><broken&></plist>")
    status = {
        item["label"]: item["status"]
        for item in runtime_launchd.required_auxiliary_status(
            agents, paused_labels=frozenset({settle})
        )
    }
    assert status == {offsite: "installed", self_repair: "invalid",
                      data_health: "missing", snapshot: "missing", settle: "paused"}


def test_required_auxiliary_jobs_stay_out_of_cutover_gate(tmp_path: Path) -> None:
    # 獨立安裝嘅 job 唔可以令 install_production_runtime.sh 嘅 status_runtime 失敗。
    gated = {label for labels in (*DOMAIN_LABELS.values(), CENTRAL_LABELS) for label in labels}
    assert gated.isdisjoint(runtime_launchd.REQUIRED_AUXILIARY_LABELS)
    root = tmp_path / "production"
    agents = tmp_path / "LaunchAgents"
    _aligned_fixture(agents, root)
    result = collect_runtime_alignment(
        {name: root for name in DOMAIN_LABELS},
        control_root=root, launch_agents_root=agents, probe_loaded=False,
    )
    assert result["status"] == "aligned"


def test_warmup_retry_is_registered_for_runtime_and_rollback():
    from shared_wong_choi.runtime_launchd import DOMAIN_LABELS
    label = 'com.antigravity.nba-wong-choi.warmup-retry'
    assert label in DOMAIN_LABELS['nba']
    installer = Path(__file__).resolve().parents[2] / 'central_wong_choi/install_production_runtime.sh'
    source = installer.read_text()
    assert label in source.split('LABELS=(', 1)[1].split(')', 1)[0]
    assert 'for label in $LABELS; do' in source.split('restore_runtime()', 1)[1]
