"""Prevent NBA tests from contacting external services."""
import ipaddress
import socket

import pytest


@pytest.fixture(autouse=True)
def _isolated_notice_state(monkeypatch, tmp_path_factory):
    """K221：notify_once 三態狀態檔（<控制根>/notify_once）每個測試各自一份，唔寫真控制根。"""
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path_factory.mktemp("control")))


@pytest.fixture(autouse=True)
def _block_external_connections(monkeypatch):
    original = socket.socket.connect
    original_resolve = socket.getaddrinfo
    blocked = []

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            host = address[0]
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host.lower() == "localhost"
            if not local:
                blocked.append(address)
                raise OSError("External network disabled in NBA tests")
        return original(sock, address)

    def resolve(host, *args, **kwargs):
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host in (None, "localhost")
        if not local:
            blocked.append(host)
            raise OSError("External DNS disabled in NBA tests")
        return original_resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket.socket, "connect", connect)
    yield
    assert not blocked, f"NBA test attempted external connections: {blocked}"
