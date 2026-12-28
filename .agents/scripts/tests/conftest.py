"""Keep per-test operational records away from the real control directory."""
import socket

import pytest

# codex_delegate._run_agy 行 agy 之前會用 socket.create_connection 試連呢個 host（I494）。
AGY_PREFLIGHT_HOST = "oauth2.googleapis.com"


@pytest.fixture(autouse=True)
def isolated_control_root(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))


class _FakeConnection:
    def close(self):
        pass


@pytest.fixture(autouse=True)
def agy_preflight_online(monkeypatch):
    """假扮 _run_agy 嘅 Google 連線預檢成功，斷網都唔會假失敗。

    只攔預檢個 host，其他連線照行真嘢。專測預檢嘅測試（test_run_agy_*）喺測試入面
    自己再 monkeypatch socket.create_connection，會蓋過呢度，原本作用不變。
    """
    real = socket.create_connection

    def create_connection(address, *args, **kwargs):
        if address[0] == AGY_PREFLIGHT_HOST:
            return _FakeConnection()
        return real(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", create_connection)
