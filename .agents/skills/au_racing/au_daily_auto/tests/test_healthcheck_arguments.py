"""打 --help 唔可以真跑體檢同發訊息（2026-12-26 誤發兩次）。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_healthcheck
import au_notify


def test_unknown_arguments_do_not_run_or_notify(monkeypatch):
    monkeypatch.setattr(au_notify, "push", lambda *a, **k: pytest.fail("發咗訊息"))
    monkeypatch.setattr(au_healthcheck, "recover_killed_evening", lambda *a, **k: pytest.fail("真跑咗"))
    assert au_healthcheck.main(["--help"]) == 0
    assert au_healthcheck.main(["--dry-run"]) == 2


@pytest.mark.parametrize("state,field", [("degraded", "issues"), ("unanalysed", "missing")])
def test_health_crash_after_result_reports_affected_meeting(monkeypatch, state, field, capsys):
    notices = []
    monkeypatch.setattr(au_healthcheck, "check", lambda *a, **k: {"state": state, field: ["Example"]})
    monkeypatch.setattr(au_healthcheck, "blend_health", lambda *a: None)
    monkeypatch.setattr(au_healthcheck, "weekly_field_health_digest", lambda: None)
    monkeypatch.setattr(au_notify, "push", notices.append)
    def crash(**kwargs):
        raise RuntimeError("rotated run log")
    monkeypatch.setattr(au_healthcheck, "recover_killed_evening", crash)
    assert au_healthcheck.main(["2026-12-19"]) == 2
    assert any("Example" in n for n in notices)
    assert "rotated run log" in capsys.readouterr().err
    monkeypatch.setattr(au_healthcheck, "recover_killed_evening", lambda **k: None)
    monkeypatch.setattr(au_healthcheck, "start_analysis_recovery", lambda *a: (False, "busy"))
    assert au_healthcheck.main(["2026-12-19"]) == 1
