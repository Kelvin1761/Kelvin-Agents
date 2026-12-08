"""Keep per-test operational records away from the real control directory."""
import pytest


@pytest.fixture(autouse=True)
def isolated_control_root(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
