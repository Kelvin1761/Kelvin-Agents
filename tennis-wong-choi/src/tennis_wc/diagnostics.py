from __future__ import annotations

import socket
from urllib.request import Request, urlopen


def run_network_check() -> dict:
    hosts = ["google.com", "sportsbet.com.au", "www.sportsbet.com.au"]
    for host in hosts:
        _resolve_host(host)
    https = {
        "google": _http_head("https://www.google.com"),
        "sportsbet_tennis": _http_head("https://www.sportsbet.com.au/betting/tennis"),
    }
    # 保留基準完整探測次序（再查全部 DNS、再獨立查 Sportsbet DNS 同 HTTPS），並用最後一輪結果寫明細。
    dns = {host: _resolve_host(host) for host in hosts}
    if any(result.get("ok") for result in dns.values()):
        dns["www.sportsbet.com.au"] = _resolve_host("www.sportsbet.com.au")
        if dns["www.sportsbet.com.au"].get("ok"):
            https["sportsbet_tennis"] = _http_head("https://www.sportsbet.com.au/betting/tennis")
    return {
        "dns": dns,
        "https": https,
        "diagnosis": _diagnose(dns, https),
    }


def _resolve_host(host: str) -> dict:
    try:
        addresses = sorted({item[4][0] for item in socket.getaddrinfo(host, 443)})
        return {"ok": True, "addresses": addresses[:5], "error": None}
    except Exception as exc:
        return {"ok": False, "addresses": [], "error": str(exc)}


def _http_head(url: str) -> dict:
    try:
        request = Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=10) as response:
            return {"ok": True, "status": response.status, "error": None}
    except Exception as exc:
        return {"ok": False, "status": None, "error": str(exc)}


def _diagnose(dns: dict[str, dict], https: dict[str, dict]) -> str:
    # 根據最終有效嘅探測結果判診斷碼，確保 diagnosis 同明細一致。
    if not any(result.get("ok") for result in dns.values()):
        return "system_dns_unavailable"
    if not dns.get("www.sportsbet.com.au", {}).get("ok"):
        return "sportsbet_dns_unavailable"
    if not https.get("sportsbet_tennis", {}).get("ok"):
        return "sportsbet_https_unavailable"
    return "network_ready"


def format_network_failure(check: dict) -> str:
    """將 preflight 失敗濃縮成一行，寫明診斷碼同邊個 DNS／HTTPS 出事。"""
    diagnosis = str(check.get("diagnosis") or "unknown")
    details: list[str] = []
    for kind in ("dns", "https"):
        entries = check.get(kind)
        if not isinstance(entries, dict):
            continue
        for name, result in entries.items():
            if not isinstance(result, dict) or result.get("ok"):
                continue
            raw_error = result.get("error")
            if raw_error is not None and str(raw_error).strip():
                reason = " ".join(str(raw_error).split())[:120]
            elif result.get("status") is not None:
                reason = f"status={result['status']}"
            else:
                reason = "failed"
            details.append(f"{kind} {name}: {reason}")
    return "; ".join([diagnosis, *details])
