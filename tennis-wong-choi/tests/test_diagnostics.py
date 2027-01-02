"""網球網絡預檢：保留基準完整探測次序，並以最後一輪結果判診斷同寫明邊個 DNS／HTTPS 出事。"""
from __future__ import annotations

import pytest

from scripts import tennis_daily_schedule as scheduler
from tennis_wc import diagnostics


def test_run_network_check_keeps_baseline_probe_order_when_ready(monkeypatch) -> None:
    dns_calls: list[str] = []
    https_calls: list[str] = []

    def fake_resolve(host: str) -> dict:
        dns_calls.append(host)
        return {"ok": True, "addresses": ["192.0.2.1"], "error": None}

    def fake_head(url: str) -> dict:
        https_calls.append(url)
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(diagnostics, "_resolve_host", fake_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()

    assert dns_calls == [
        "google.com",
        "sportsbet.com.au",
        "www.sportsbet.com.au",
        "google.com",
        "sportsbet.com.au",
        "www.sportsbet.com.au",
        "www.sportsbet.com.au",
    ]
    assert https_calls == [
        "https://www.google.com",
        "https://www.sportsbet.com.au/betting/tennis",
        "https://www.sportsbet.com.au/betting/tennis",
    ]
    assert result["diagnosis"] == "network_ready"


@pytest.mark.parametrize(
    "dns_errors, https_errors, expected",
    [
        (
            {
                "google.com": "dns fail",
                "sportsbet.com.au": "dns fail",
                "www.sportsbet.com.au": "dns fail",
            },
            {},
            "system_dns_unavailable",
        ),
        ({"www.sportsbet.com.au": "dns fail"}, {}, "sportsbet_dns_unavailable"),
        ({}, {"https://www.sportsbet.com.au/betting/tennis": "timed out"}, "sportsbet_https_unavailable"),
        ({}, {}, "network_ready"),
    ],
)
def test_run_network_check_diagnosis_matches_final_probe(monkeypatch, dns_errors, https_errors, expected) -> None:
    def fake_resolve(host: str) -> dict:
        err = dns_errors.get(host)
        return {"ok": err is None, "addresses": [] if err else ["192.0.2.1"], "error": err}

    def fake_head(url: str) -> dict:
        err = https_errors.get(url)
        return {"ok": err is None, "status": None if err else 200, "error": err}

    monkeypatch.setattr(diagnostics, "_resolve_host", fake_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()

    assert result["diagnosis"] == expected


def test_run_network_check_recovers_on_repeat_probe(monkeypatch) -> None:
    # 情境一：www DNS 頭兩次失敗（連帶 HTTPS 首次失敗），第三次先恢復。
    dns_attempts = {"www.sportsbet.com.au": 0}
    https_attempts = {"https://www.sportsbet.com.au/betting/tennis": 0}

    def flaky_dns_resolve(host: str) -> dict:
        if host == "www.sportsbet.com.au":
            dns_attempts[host] += 1
            if dns_attempts[host] < 3:
                return {"ok": False, "addresses": [], "error": f"temp dns fail {dns_attempts[host]}"}
        return {"ok": True, "addresses": ["192.0.2.1"], "error": None}

    def flaky_dns_head(url: str) -> dict:
        if url == "https://www.sportsbet.com.au/betting/tennis":
            https_attempts[url] += 1
            if https_attempts[url] == 1:
                return {"ok": False, "status": None, "error": "temp dns fail"}
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(diagnostics, "_resolve_host", flaky_dns_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", flaky_dns_head)

    dns_result = diagnostics.run_network_check()
    assert dns_result["diagnosis"] == "network_ready"
    assert dns_result["dns"]["www.sportsbet.com.au"]["ok"] is True
    assert dns_result["https"]["sportsbet_tennis"]["ok"] is True
    assert dns_attempts["www.sportsbet.com.au"] == 3
    assert https_attempts["https://www.sportsbet.com.au/betting/tennis"] == 2

    # 情境二：Sportsbet HTTPS HEAD 首次逾時，第二次恢復。
    head_attempts = 0

    def flaky_head(url: str) -> dict:
        nonlocal head_attempts
        if url == "https://www.sportsbet.com.au/betting/tennis":
            head_attempts += 1
            if head_attempts == 1:
                return {"ok": False, "status": None, "error": "timed out"}
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(
        diagnostics,
        "_resolve_host",
        lambda host: {"ok": True, "addresses": ["192.0.2.1"], "error": None},
    )
    monkeypatch.setattr(diagnostics, "_http_head", flaky_head)

    https_result = diagnostics.run_network_check()
    assert https_result["diagnosis"] == "network_ready"
    assert https_result["https"]["sportsbet_tennis"]["ok"] is True
    assert head_attempts == 2


def test_run_network_check_recovers_after_full_first_round_outage(monkeypatch) -> None:
    dns_attempts = {"google.com": 0, "sportsbet.com.au": 0, "www.sportsbet.com.au": 0}
    https_attempts = {"https://www.google.com": 0, "https://www.sportsbet.com.au/betting/tennis": 0}

    def fake_resolve(host: str) -> dict:
        dns_attempts[host] += 1
        if dns_attempts[host] == 1:
            return {"ok": False, "addresses": [], "error": "first round offline"}
        return {"ok": True, "addresses": ["192.0.2.1"], "error": None}

    def fake_head(url: str) -> dict:
        https_attempts[url] += 1
        if https_attempts[url] == 1:
            return {"ok": False, "status": None, "error": "first round offline"}
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(diagnostics, "_resolve_host", fake_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()

    assert result["diagnosis"] == "network_ready"
    assert all(entry["ok"] for entry in result["dns"].values())
    assert result["https"]["sportsbet_tennis"]["ok"] is True
    assert dns_attempts == {"google.com": 2, "sportsbet.com.au": 2, "www.sportsbet.com.au": 3}
    assert https_attempts == {"https://www.google.com": 1, "https://www.sportsbet.com.au/betting/tennis": 2}


def test_run_network_check_fails_when_sportsbet_head_times_out_on_second_probe(monkeypatch) -> None:
    head_attempts = 0

    def fake_head(url: str) -> dict:
        nonlocal head_attempts
        if url == "https://www.sportsbet.com.au/betting/tennis":
            head_attempts += 1
            if head_attempts == 2:
                return {"ok": False, "status": None, "error": "timed out"}
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(
        diagnostics,
        "_resolve_host",
        lambda host: {"ok": True, "addresses": ["192.0.2.1"], "error": None},
    )
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()

    assert result["diagnosis"] == "sportsbet_https_unavailable"
    assert result["https"]["sportsbet_tennis"]["ok"] is False
    assert head_attempts == 2
    assert "https sportsbet_tennis: timed out" in diagnostics.format_network_failure(result)


def test_run_network_check_keeps_last_probe_error_on_repeat_failure(monkeypatch) -> None:
    dns_calls = 0
    https_calls = 0

    def fake_resolve(host: str) -> dict:
        nonlocal dns_calls
        if host == "www.sportsbet.com.au":
            dns_calls += 1
            return {"ok": False, "addresses": [], "error": f"dns fail {dns_calls}"}
        return {"ok": True, "addresses": ["192.0.2.1"], "error": None}

    def fake_head(url: str) -> dict:
        nonlocal https_calls
        if url == "https://www.sportsbet.com.au/betting/tennis":
            https_calls += 1
            return {"ok": False, "status": None, "error": f"https fail {https_calls}"}
        return {"ok": True, "status": 200, "error": None}

    monkeypatch.setattr(diagnostics, "_resolve_host", fake_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()
    assert result["diagnosis"] == "sportsbet_dns_unavailable"
    assert dns_calls == 3
    assert https_calls == 1
    assert result["dns"]["www.sportsbet.com.au"]["error"] == "dns fail 3"
    assert "dns www.sportsbet.com.au: dns fail 3" in diagnostics.format_network_failure(result)


def test_run_network_check_stops_after_second_full_dns_round_failure(monkeypatch) -> None:
    dns_calls: list[str] = []
    https_calls: list[str] = []

    def fake_resolve(host: str) -> dict:
        dns_calls.append(host)
        return {"ok": False, "addresses": [], "error": f"system dns down {len(dns_calls)}"}

    def fake_head(url: str) -> dict:
        https_calls.append(url)
        return {"ok": False, "status": None, "error": "system dns down"}

    monkeypatch.setattr(diagnostics, "_resolve_host", fake_resolve)
    monkeypatch.setattr(diagnostics, "_http_head", fake_head)

    result = diagnostics.run_network_check()
    assert result["diagnosis"] == "system_dns_unavailable"
    assert dns_calls == [
        "google.com",
        "sportsbet.com.au",
        "www.sportsbet.com.au",
        "google.com",
        "sportsbet.com.au",
        "www.sportsbet.com.au",
    ]
    assert https_calls == ["https://www.google.com", "https://www.sportsbet.com.au/betting/tennis"]
    assert result["dns"]["google.com"]["error"] == "system dns down 4"
    assert result["dns"]["sportsbet.com.au"]["error"] == "system dns down 5"
    assert result["dns"]["www.sportsbet.com.au"]["error"] == "system dns down 6"


def test_format_network_failure_names_failed_dns_and_https() -> None:
    check = {
        "dns": {
            "google.com": {"ok": True, "addresses": ["192.0.2.1"], "error": None},
            "sportsbet.com.au": {"ok": True, "addresses": ["192.0.2.2"], "error": None},
            "www.sportsbet.com.au": {"ok": False, "addresses": [], "error": "line1\n  line2 " + "x" * 200},
        },
        "https": {
            "google": {"ok": True, "status": 200, "error": None},
            "sportsbet_tennis": {"ok": False, "status": 503, "error": None},
        },
        "diagnosis": "sportsbet_dns_unavailable",
    }

    text = diagnostics.format_network_failure(check)

    assert text.startswith("sportsbet_dns_unavailable; ")
    assert "dns www.sportsbet.com.au: line1 line2 " in text
    assert "\n" not in text
    assert len(text.split("dns www.sportsbet.com.au: ", 1)[1].split(";", 1)[0]) == 120
    assert "https sportsbet_tennis: status=503" in text
    assert "google.com" not in text
    assert "https google" not in text
    assert diagnostics.format_network_failure({"diagnosis": "sportsbet_dns_unavailable"}) == "sportsbet_dns_unavailable"


def test_preflight_reports_which_dns_and_https_failed(monkeypatch) -> None:
    check = {
        "dns": {
            "google.com": {"ok": True, "addresses": ["192.0.2.1"], "error": None},
            "sportsbet.com.au": {"ok": True, "addresses": ["192.0.2.2"], "error": None},
            "www.sportsbet.com.au": {"ok": False, "addresses": [], "error": "[Errno 8] nodename nor servname provided"},
        },
        "https": {
            "google": {"ok": True, "status": 200, "error": None},
            "sportsbet_tennis": {"ok": False, "status": None, "error": "timed out"},
        },
        "diagnosis": "sportsbet_dns_unavailable",
    }
    monkeypatch.setattr(diagnostics, "run_network_check", lambda: check)

    with pytest.raises(scheduler.TemporaryDataUnavailable) as exc_info:
        scheduler.preflight()

    message = str(exc_info.value)
    assert "sportsbet_dns_unavailable" in message
    assert "dns www.sportsbet.com.au: [Errno 8] nodename nor servname provided" in message
    assert "https sportsbet_tennis: timed out" in message
    assert "dns google.com" not in message
    assert "https google" not in message
