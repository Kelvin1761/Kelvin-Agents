from __future__ import annotations

import socket
import sys
from datetime import datetime
from pathlib import Path

import pytest


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.network_readiness import seconds_until, unresolved_hosts, wait_until_resolvable


def test_unresolved_hosts_reports_only_dns_failures() -> None:
    def resolver(host: str, *_args, **_kwargs):
        if host == "offline.example":
            raise socket.gaierror("not ready")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))]

    assert unresolved_hosts(
        ["online.example", "offline.example"], resolver=resolver
    ) == ["offline.example"]


def test_wait_until_resolvable_retries_wake_dns_with_bounded_backoff() -> None:
    calls = 0
    sleeps: list[float] = []

    def resolver(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise socket.gaierror("network is still waking")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))]

    assert wait_until_resolvable(
        ["example.test"],
        delays=(0, 15, 30, 60),
        resolver=resolver,
        sleeper=sleeps.append,
    ) == (True, [], 3)
    assert sleeps == [15, 30]


def test_wait_until_resolvable_stops_after_configured_attempts() -> None:
    def resolver(*_args, **_kwargs):
        raise socket.gaierror("still offline")

    assert wait_until_resolvable(
        ["example.test"],
        delays=(0, 1, 2),
        resolver=resolver,
        sleeper=lambda _delay: None,
    ) == (False, ["example.test"], 3)


def test_wait_until_resolvable_rejects_invalid_retry_plan() -> None:
    with pytest.raises(ValueError):
        wait_until_resolvable(["example.test"], delays=())
    with pytest.raises(ValueError):
        wait_until_resolvable(["example.test"], delays=(0, -1))


@pytest.mark.parametrize("now, until, expected", [
    ("2026-12-25 22:30", "02:30", 4 * 3600),
    ("2026-12-25 19:00", "21:30", 2.5 * 3600),
    ("2026-12-26 01:00", "02:30", 1.5 * 3600),
    ("2026-12-26 02:30", "02:30", 0),       # 已經到鐘，唔好等到聽日
    ("2026-12-26 09:00", "02:30", 0),
])
def test_seconds_until_only_counts_tonights_cutoff(now, until, expected) -> None:
    assert seconds_until(until, datetime.fromisoformat(now)) == expected


class _Outage:
    """假時鐘；每次 DNS 查詢失敗都要 `dns_cost` 秒。"""

    def __init__(self, back_at: float, dns_cost: float = 0.0) -> None:
        self.now, self.back_at, self.dns_cost = 0.0, back_at, dns_cost

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def resolve(self, *_args, **_kwargs):
        if self.now < self.back_at:
            self.now += self.dns_cost
            raise socket.gaierror("offline")
        return []

    def wait(self, max_wait: float):
        return wait_until_resolvable(["example.test"], delays=(0, 15), resolver=self.resolve,
                                     sleeper=self.sleep, max_wait=max_wait, clock=lambda: self.now)


def test_long_wait_starts_soon_after_the_network_returns() -> None:
    outage = _Outage(back_at=7200)
    ok, missing, _ = outage.wait(4 * 3600)
    assert (ok, missing) == (True, [])
    assert 7200 <= outage.now <= 7260


def test_long_wait_is_bounded_by_wall_clock_even_when_dns_is_slow() -> None:
    outage = _Outage(back_at=float("inf"), dns_cost=30)
    ok, missing, _ = outage.wait(3600)
    assert (ok, missing) == (False, ["example.test"])
    assert 3600 <= outage.now <= 3630
