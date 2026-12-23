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
