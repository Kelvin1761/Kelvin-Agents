from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parents[2]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.adapters import create_adapter  # noqa: E402
from shared_wong_choi.command_adapter import last_json_object  # noqa: E402
from shared_wong_choi.contracts import (  # noqa: E402
    Domain,
    Operation,
    RunIdentity,
    RunRequest,
    RunState,
)


def test_last_json_object_accepts_one_line_output() -> None:
    assert last_json_object('log line\n{"status":"complete"}\n') == {
        "status": "complete"
    }


def test_last_json_object_accepts_pretty_json_after_logs() -> None:
    output = 'before\n{\n  "status": "ok",\n  "detail": {"events": 3}\n}\n'
    assert last_json_object(output) == {"status": "ok", "detail": {"events": 3}}


def test_last_json_object_rejects_trailing_non_json() -> None:
    assert last_json_object('{"status":"ok"}\ntrailing log\n') is None


def test_failed_run_prefers_payload_errors_over_stderr_notice(tmp_path: Path) -> None:
    stderr_notice = (
        "corpus_paths：語料排除 32 個場次"
        "（post_race_extraction ×32；見 shared_racing/resources/au_corpus_exclusions.json）\n"
    )
    payload = {
        "mode": "evening",
        "status": "failed",
        "errors": [
            {
                "at": "2026-12-23T04:15:46+11:00",
                "step": "evening",
                "message": "RuntimeError: progressive publisher exited before queue drained",
            }
        ],
    }

    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            1,
            stdout="ordinary log\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            stderr=stderr_notice,
        )

    request = RunRequest(
        identity=RunIdentity(Domain.AU, "evening", date(2026, 12, 22), "22:30", 1),
        operation=Operation.PREDICT,
    )
    result = create_adapter(Domain.AU, REPO_ROOT, tmp_path, runner=runner).execute(request)
    manifest = json.loads(Path(result.artifacts[0]).read_text(encoding="utf-8"))

    assert result.state is RunState.FAILED
    assert result.detail["error"] == "[evening] RuntimeError: progressive publisher exited before queue drained"
    assert manifest["errors"] == [
        "[evening] RuntimeError: progressive publisher exited before queue drained"
    ]
    assert "corpus_paths" not in manifest["errors"][0]
    assert "corpus_paths" in result.detail["stderr_tail"]


def test_partial_reasons_reach_the_ledger_in_plain_words() -> None:
    from shared_wong_choi.command_adapter import _partial_reasons
    assert _partial_reasons({"status": "temporary_failure", "reason": "another_run_active_timeout"}) == ["another_run_active_timeout"]
    assert _partial_reasons({"steps": [
        {"step": "outcome", "status": "odds-degraded", "meetings": ["Hobart"], "display_issues": ["Wangaratta R2: 9/11 runners"]},
        {"step": "outcome", "status": "partial", "reasons": ["odds_missing", "display_issues"], "retryable": None},
        {"step": "other", "reasons": ["ignored"]}, "junk"]}) == [
        "meetings: Hobart", "display_issues: Wangaratta R2: 9/11 runners", "reasons: odds_missing; display_issues"]
    assert _partial_reasons({"steps": "bad"}) == []
    assert _partial_reasons({"status": "temporary_failure", "error": "injury report unavailable"}) == ["injury report unavailable"]


def test_temporary_failure_without_json_still_leaves_a_reason(tmp_path: Path) -> None:
    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 75, stdout="", stderr="first\ntrade journal unreadable\n\n")

    request = RunRequest(
        identity=RunIdentity(Domain.AU, "morning", date(2026, 12, 22), "10:00", 1), operation=Operation.PREDICT)
    result = create_adapter(Domain.AU, REPO_ROOT, tmp_path, runner=runner).execute(request)
    warnings = json.loads(Path(result.artifacts[0]).read_text(encoding="utf-8"))["warnings"]
    assert result.state is RunState.PARTIAL
    assert "退出碼 75，冇結果輸出；最後一行：trade journal unreadable" in warnings


def test_run_records_start_and_end_code_version(tmp_path: Path, monkeypatch) -> None:
    """I357：長班中途換版要喺帳面睇得到，三條完結路都要有；唔影響 run 結果。"""
    def ok(command):
        return subprocess.CompletedProcess(command, 0, stdout='{"status":"complete"}\n', stderr="")

    def slow(command):
        raise subprocess.TimeoutExpired(command, 1)

    def broken(command):
        raise OSError("boom")

    for slot, runner in (("22:30", ok), ("22:31", slow), ("22:32", broken)):
        adapter = create_adapter(Domain.AU, REPO_ROOT, tmp_path, runner=runner)
        versions = iter(["a" * 40, "b" * 40])
        monkeypatch.setattr(adapter, "_code_version", lambda: next(versions))
        result = adapter.execute(RunRequest(
            identity=RunIdentity(Domain.AU, "evening", date(2026, 12, 22), slot, 1), operation=Operation.PREDICT))
        saved = json.loads(Path(result.artifacts[0]).read_text(encoding="utf-8"))
        recorded = [op["detail"]["code_version"] for op in saved["operations"] if "code_version" in op.get("detail", {})]
        assert recorded == [{"start": "a" * 40, "end": "b" * 40}], slot
    plain = create_adapter(Domain.AU, REPO_ROOT, tmp_path)
    assert len(plain._code_version()) == 40
    plain.repo_root = tmp_path          # 唔係 git 目錄：記 None，唔拋錯
    assert plain._code_version() is None


def test_only_network_caused_partial_records_current_dns_evidence(tmp_path, monkeypatch):
    from shared_wong_choi import network_readiness as net
    from unittest.mock import Mock

    hosts = list(net.ONLINE_HOSTS)
    probe = Mock(side_effect=[hosts, hosts[:1], [], hosts, hosts])
    monkeypatch.setattr(net, "unresolved_hosts", probe)
    dns = {"status": "partial", "error": "<urlopen error [Errno 8] nodename nor servname provided>"}
    espn = {"status": "temporary_failure", "error": "ESPN schedule source unavailable"}
    cases = [
        (75, dns, "", "outage"), (75, dns, "", "connection"),
        (75, espn, "ESPN scoreboard 2026-12-29 network: TimeoutError: timed out", "connection"),
        (75, espn, "ESPN scoreboard 2026-12-29 HTTP 429 rate_limit", None),
        (75, espn, "ESPN scoreboard 2026-12-28 network: URLError: offline\n"
                   "ESPN scoreboard 2026-12-29 format: expected an events list", None),
        (75, {"errors": [{"message": "TemporaryFailure: 冇 base（URLError: nodename nor servname provided）"}]}, "", "outage"),
        (75, {"errors": ["DNSerror", "RuntimeError: missing template"]}, "", None),
        (75, {"error": "lock timed out", "warnings": ["DNSError"]}, "", None),
        (75, {}, "curl: (6) Could not resolve host: upstream.example", "outage"),
        (75, {}, "nodename nor servname provided\nValueError: invalid date", None),
        (75, {}, "", None), (1, dns, "", None), (0, {"status": "ok"}, "", None),
    ]
    for attempt, (code, payload, stderr, expected) in enumerate(cases, 1):
        def runner(cmd):
            return subprocess.CompletedProcess(cmd, code, stdout=json.dumps(payload), stderr=stderr)
        req = RunRequest(RunIdentity(Domain.NBA, "pregame", date(2026, 12, 29), "13:00", attempt), Operation.PREDICT)
        result = create_adapter(Domain.NBA, REPO_ROOT, tmp_path, runner=runner).execute(req)
        recorded = json.loads(Path(result.artifacts[0]).read_text())["operations"][-1]["detail"]
        assert recorded.get("network_failure") == result.detail.get("network_failure") == expected
    assert probe.call_count == 5
