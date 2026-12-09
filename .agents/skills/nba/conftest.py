"""Prevent NBA tests from contacting external services."""
import ipaddress
import socket

import pytest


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
