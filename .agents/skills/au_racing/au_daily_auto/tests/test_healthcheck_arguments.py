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
