#!/usr/bin/env python3
"""Bounded DNS readiness gate for launchd-started schedulers.

macOS can fire a calendar job before networking and DNS have recovered after
wake.  Starting the real workflow in that window produces several unrelated
looking failures at once, so wait here before any remote dependency is used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from pathlib import Path


ONLINE_HOSTS = ("github.com", "api.telegram.org")
DEFAULT_DELAYS = (0, 15, 30, 60, 60, 60, 60, 60)
POLL_SECONDS = 60
RETRY_WAIT_SECONDS = 60
#: `--until` 指住嘅鐘數已經過咗（例如半夜重開機先補跑）就唔好等到聽日。
MAX_UNTIL_SECONDS = 6 * 3600


_CONNECTION_ERROR = re.compile(
    r"DNSError|gaierror|nodename nor servname|name or service not known|temporary failure in name resolution"
    r"|could not resolve host|network is (?:down|unreachable)|no route to host|ERR_INTERNET_DISCONNECTED"
    r"|connection (?:reset|aborted|refused)|(?:connect(?:ion)?|<urlopen error|socket) timed out", re.I)


def transport_failure(payload: dict, stderr: str) -> bool:
    # Use the failing operation. Old warnings and notification failures can accompany an unrelated bug.
    errors = payload.get("errors") or []
    if not isinstance(errors, list):
        return False
    reasons = [str(item.get("message") if isinstance(item, dict) else item) for item in errors]
    if payload.get("error"):
        reasons.append(str(payload["error"]))
    if not reasons:
        reason = payload.get("reason")
        if not reason and not payload:
            # A non-JSON child may have only a final curl/DNS error on stderr.
            reason = next((line for line in reversed(stderr.splitlines()) if line.strip()), "")
        reasons = [str(reason)]
    if payload.get("reason") in ("lineup_discovery_failed", "racecard_discovery_failed") and reasons == ["timed out"]:
        return True
    if reasons == ["ESPN schedule source unavailable"]:
        queries = [line for line in stderr.splitlines() if line.startswith("ESPN scoreboard ")]
        return bool(queries) and all(re.match(r"ESPN scoreboard [0-9-]+ network:", line) for line in queries)
    return all(_CONNECTION_ERROR.search(reason) for reason in reasons)


def seconds_until(clock_time: str, now: datetime) -> float:
    """Seconds to the next HH:MM; 0 when that is too far away to be tonight's cutoff."""
    target = datetime.strptime(clock_time, "%H:%M").time()
    due = datetime.combine(now.date(), target)
    if due <= now:
        due += timedelta(days=1)
    seconds = (due - now).total_seconds()
    return seconds if seconds <= MAX_UNTIL_SECONDS else 0.0


def unresolved_hosts(
    hosts: Iterable[str],
    *,
    resolver: Callable[..., object] = socket.getaddrinfo,
) -> list[str]:
    """Return hosts that DNS cannot resolve right now."""
    unresolved: list[str] = []
    for host in hosts:
        try:
            resolver(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            unresolved.append(host)
    return unresolved


def wait_until_resolvable(
    hosts: Sequence[str],
    *,
    delays: Sequence[float] = DEFAULT_DELAYS,
    resolver: Callable[..., object] = socket.getaddrinfo,
    sleeper: Callable[[float], None] = time.sleep,
    max_wait: float = 0.0,
    clock: Callable[[], float] = time.time,
    on_long_wait: Callable[[], None] = lambda: None,
) -> tuple[bool, list[str], int]:
    """Wait for every host to resolve, returning status, failures and attempts.

    After `delays` run out, keep polling until `max_wait` seconds of wall clock
    have passed since the start (a DNS attempt itself can take many seconds).
    `on_long_wait` runs once, just before that long polling phase starts.
    """
    if not hosts:
        raise ValueError("at least one host is required")
    if not delays or any(delay < 0 for delay in delays):
        raise ValueError("delays must contain non-negative values")

    started = clock()
    missing = list(hosts)
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            sleeper(delay)
        missing = unresolved_hosts(hosts, resolver=resolver)
        if not missing:
            return True, [], attempt
    attempts = len(delays)
    if max_wait - (clock() - started) > 0:
        on_long_wait()
    while (left := max_wait - (clock() - started)) > 0:
        sleeper(min(POLL_SECONDS, left))
        attempts += 1
        missing = unresolved_hosts(hosts, resolver=resolver)
        if not missing:
            return True, [], attempts
    return False, missing, attempts


def write_waiting_record(path: Path, mode: str, review_day: str) -> None:
    """長等期間未有 run log，留低記錄等重開機／被殺之後補跑檢查認得到；欄位同 run log 一致。

    `waiting_pid` 係呢個等候程序，補跑檢查用嚟分辨「仲等緊」定「死咗」。等完會刪；寫唔到唔可以阻住開工。
    """
    record = {"mode": mode, "review_day": review_day, "status": "running", "completed_at": None,
              "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "waiting_pid": os.getpid()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        print(f"waiting record not written: {exc}", flush=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", action="append", required=True)
    parser.add_argument(
        "--delays",
        default=",".join(str(delay) for delay in DEFAULT_DELAYS),
        help="comma-separated seconds before each DNS attempt",
    )
    parser.add_argument(
        "--until", metavar="HH:MM",
        help="after --delays, keep polling until this local time (ignored if over 6 hours away)",
    )
    parser.add_argument("--waiting-dir", type=Path,
                        help="write a waiting-<mode>-*.json record here during the long wait")
    parser.add_argument("--mode", default="")
    parser.add_argument("--review-day", default="")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        delays = tuple(int(value) for value in args.delays.split(","))
        max_wait = seconds_until(args.until, datetime.now()) if args.until else 0.0
        record = None
        if args.waiting_dir:
            record = args.waiting_dir / f"waiting-{args.mode}-{datetime.now():%Y%m%dT%H%M%S}.json"
        ok, missing, attempts = wait_until_resolvable(
            args.host, delays=delays, max_wait=max_wait,
            on_long_wait=(lambda: write_waiting_record(record, args.mode, args.review_day)) if record else (lambda: None))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if record:
        try:
            record.unlink(missing_ok=True)
        except OSError as exc:  # 刪唔到都唔可以阻住開工；留低嘅記錄補跑檢查會當死 run 處理
            print(f"waiting record not removed: {exc}", flush=True)
    if ok:
        print(f"network ready after {attempts} DNS attempt(s)")
        return 0
    print(f"network still unavailable after {attempts} DNS attempt(s): {', '.join(missing)}")
    return 75


if __name__ == "__main__":
    raise SystemExit(main())
