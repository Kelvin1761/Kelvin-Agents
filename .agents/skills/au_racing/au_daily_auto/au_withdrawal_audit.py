"""Read-only RA cross-check for the existing AU health job. Does not decide starters."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import unquote
import urllib.request
from zoneinfo import ZoneInfo

import au_daily_schedule as schedule
from au_board_coverage import _one_per, _number
import ra_fields as ra

SYDNEY = ZoneInfo("Australia/Sydney")


class _Direct(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _download(key):
    """Run in a short-lived subprocess so slow DNS and trickling bodies are bounded."""
    opener = urllib.request.build_opener(_Direct())
    request = urllib.request.Request(ra._page_url('Scratchings', key), headers={
        "User-Agent": "WongChoi-Healthcheck/1.0", "Cache-Control": "no-cache"})
    with opener.open(request, timeout=9) as response:
        stamp = parsedate_to_datetime(response.headers.get("Date", ""))
        if (response.status != 200 or response.geturl() != request.full_url
                or stamp.utcoffset() is None or not -60 <= time.time()-stamp.timestamp() <= 300
                or int(response.headers.get('Age', '0')) not in range(301)):
            raise ValueError("RA stale or unexpected response")
        body = response.read(500001)
        if not ra.MIN_BYTES <= len(body) <= 500000:
            raise ValueError("RA page size")
        return body


def _read_live():
    """No disk cache, no retries. Bound the extra work of the existing health job."""
    deadline = time.monotonic() + 120
    allowed = time.monotonic()

    def fetch(key):
        nonlocal allowed
        if max(allowed, time.monotonic()) + 10 > deadline:
            raise TimeoutError("RA time budget")
        delay = allowed - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        remaining = deadline - time.monotonic()
        if remaining < 1:
            raise TimeoutError("RA time budget")
        try:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--one"],
                input=key.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=min(13, remaining), check=True)
            if not ra.MIN_BYTES <= len(proc.stdout) <= 500000:
                raise ValueError("RA invalid response")
            return proc.stdout.decode("utf-8")
        except subprocess.SubprocessError as exc:
            raise OSError('RA request failed') from exc
        finally:
            allowed = time.monotonic() + ra.DEFAULT_DELAY
    return fetch


def _identity(root, day, venue):
    folders = []
    for folder in root.glob(day + ' *'):
        label = re.sub(r'\s+Race\s+[\d\-]+$', '', folder.name[11:]).strip()
        if folder.is_dir() and schedule._venue_key(label) == schedule._venue_key(venue):
            folders.append(folder)
    if len(folders) != 1 or folders[0].is_symlink():
        raise ValueError('ambiguous meeting')
    marker = folders[0] / ra.RA_MEETING_FILE
    if marker.is_symlink() or marker.stat().st_size > 4096:
        raise ValueError('bad descriptor')
    item = json.loads(marker.read_bytes())
    key = item['key']
    stamp, state, name = key.split(',')
    if (stamp != ra.ra_date(day) or state not in ra.STATES or item['venue'] != name
            or not re.fullmatch(r"[\w .’'&()\-]{2,90}", name)
            or not (ra.matches_venue(name, venue)
                    or schedule._venue_key(name) == schedule._venue_key(venue))):
        raise ValueError('wrong card')
    return key


def _compare(key, html, future):
    if not isinstance(html, str):
        raise ValueError("missing official page")
    soup = ra._tables(html)
    prefix = '/FreeFields/RaceProgram.aspx?Key='
    linked = {unquote(a['href'][len(prefix):]) for a in soup.select('a[href]')
              if a['href'].startswith(prefix)}
    if linked != {key}:
        raise ValueError('unverified event link')
    stale, uncertain = [], 0
    for race, withdrawals in ra.parse_scratchings(html).items():
        if race not in future:
            continue
        horses = _one_per(future[race]['horses'], 'horse_number')
        if not horses:
            raise ValueError('empty field')
        for item in withdrawals:
            number = _number(item['no'])
            if number not in horses:
                continue
            name = horses[number].get('horse_name')
            if (not isinstance(name, str) or not schedule.normalise(name)
                    or schedule.normalise(name) != schedule.normalise(item['horse'])):
                uncertain += 1
                continue
            stale.append((race, number))
    return stale, uncertain


def compare(day, payload, root, fetch, now, *, clock=None):
    """Only flag verified race / number / name intersections. No odds, stakes or user data."""
    if now.utcoffset() is None or now.astimezone(SYDNEY).date() != date.fromisoformat(day):
        raise ValueError("wrong observation day")
    problems = 0
    checked = 0
    pending = defaultdict(list)
    for entry in payload['races'].values():
        meeting = entry['meeting']
        if meeting.get('region') != 'au' or meeting.get('date') != day:
            continue
        venue = meeting['venue']
        try:
            listing = entry['races_by_analyst']
            races = _one_per(listing.get('auto', listing.get('Kelvin')), 'race_number')
            if not races:
                raise ValueError("empty card")
            future = {n: row for n, row in races.items()
                      if row.get('abandoned') is not True and _number(row['start_time']) > now.timestamp()}
            if not future:
                continue
            key = _identity(Path(root), day, venue)
            pending[key].append((venue, future))
        except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError):
            problems += 1

    def read_clock(previous):
        observed = clock() if clock is not None else now
        if (not isinstance(observed, datetime) or observed.utcoffset() is None
                or observed.timestamp() < previous.timestamp()
                or observed.astimezone(SYDNEY).date().isoformat() != day):
            raise ValueError('observation clock invalid')
        return observed

    last = now
    conflicts = []
    for key, targets in pending.items():
        if len(targets) != 1:
            problems += len(targets)
            continue
        venue, future = targets[0]
        try:
            page = fetch(key)
        except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError):
            problems += 1
            continue
        # Source errors affect one venue. A clock moving backwards invalidates
        # the entire ordering, even if it stays later than the initial sample.
        last = read_clock(last)
        try:
            # A slow request can finish after the jump. Do not issue a stale
            # pre-race withdrawal alert for a race which has already started.
            still_future = {n: row for n, row in future.items()
                            if _number(row['start_time']) > last.timestamp()}
            if not still_future:
                continue
            stale, uncertain = _compare(key, page, still_future)
        except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError):
            problems += 1
            continue
        checked += 1
        problems += int(bool(uncertain))
        conflicts.extend((venue, n, number, _number(still_future[n]['start_time']))
                         for n, number in stale)
    # Another venue's request or HTML parsing may have crossed an earlier
    # race's start even after that venue was checked.
    end = read_clock(last)
    conflicts = [item for item in conflicts if item[3] > end.timestamp()]
    return {'checked_meetings': checked, 'uncertain_meetings': problems,
            'stale_runners': len(conflicts),
            'affected_races': len({(v, n) for v, n, _, _ in conflicts}),
            'races': sorted({f'{v} R{n}' for v, n, _, _ in conflicts})}


def during_refresh(day, read_board, *, root=None, fetch=None, clock=None):
    """Reconfirm an in-flight roster alert, with one RA request per venue.

    Never unblock or restart a run. Read no score files while the writer is
    active. Do not infer a successful refresh just because a conflict vanished.
    """
    clock = clock or (lambda: datetime.now(SYDNEY))
    at = clock()
    if not _in_window(day, at):
        return None
    first = read_board()
    if not isinstance(first, dict) or not isinstance(first.get('races'), dict):
        raise ValueError('live board unavailable')
    pages = {}
    read = fetch or _read_live()

    def capture(key):
        if key not in pages:
            try:
                pages[key] = (True, read(key))
            except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
                pages[key] = (False, exc)
        ok, value = pages[key]
        if not ok:
            raise value
        return value

    # Freeze the first public card's meeting/race scope. New races appearing
    # during the refresh have no corresponding first-pass observation.
    scope, scope_uncertain = {}, False
    for entry in first['races'].values():
        try:
            meeting = entry['meeting']
            if meeting.get('region') != 'au' or meeting.get('date') != day:
                continue
            venue = meeting['venue']
            if not isinstance(venue, str) or not schedule._venue_key(venue):
                raise ValueError('invalid venue')
            key = schedule._venue_key(venue)
            rows = entry['races_by_analyst']
            races = _one_per(rows.get('auto', rows.get('Kelvin')), 'race_number')
            if key in scope or not races:
                raise ValueError('ambiguous card')
            scope[key] = set(races)
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            scope_uncertain = True

    report = assess(day, first, now=at, root=root, fetch=capture)
    if not report or not (report['stale_runners'] or report['uncertain_meetings'] or scope_uncertain):
        return report
    # The writer may have replaced the board while the official check ran.
    # Do not issue a stale warning for a superseded card or a race now off.
    current = read_board()
    if not isinstance(current, dict) or not isinstance(current.get('races'), dict):
        raise ValueError('cannot recheck current card')

    def recorded(key):
        if key not in pages:
            raise ValueError('new field, no official observation')
        return capture(key)

    end = clock()
    if end < at or (end - at).total_seconds() > 300:
        raise ValueError('observation interval invalid')
    narrowed = {'races': {}}
    retained = {}
    for label, entry in current['races'].items():
        try:
            meeting = entry['meeting']
            if meeting.get('region') != 'au' or meeting.get('date') != day:
                continue
            venue = meeting['venue']
            if not isinstance(venue, str) or not schedule._venue_key(venue):
                raise ValueError('invalid venue')
            key = schedule._venue_key(venue)
            if key not in scope:
                continue
            listing = entry['races_by_analyst']
            rows = listing.get('auto', listing.get('Kelvin'))
            if not isinstance(rows, list):
                raise ValueError('invalid card')
            old_rows = [row for row in rows if not isinstance(row, dict)
                        or _number(row.get('race_number')) in scope[key]]
            if old_rows:
                if key in retained:
                    scope_uncertain = True
                retained[key] = set(_one_per(old_rows, 'race_number'))
                narrowed['races'][label] = {**entry, 'races_by_analyst': {'auto': old_rows}}
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            # Do not let an unreadable replacement turn prior uncertainty into a pass.
            scope_uncertain = True
    result = assess(day, narrowed, now=end, root=root, fetch=recorded)
    # A different meeting or another race at this venue cannot resolve an
    # unknown result for the one that disappeared between observations.
    if result and (scope_uncertain or (report['uncertain_meetings'] and retained != scope)):
        result['uncertain_meetings'] = max(1, result['uncertain_meetings'])
    return result


def _in_window(day, now):
    if now.utcoffset() is None:
        raise ValueError('missing time zone')
    current = now.astimezone(SYDNEY)
    return day == current.date().isoformat() and current.hour >= 9


def assess(day, payload, *, now=None, root=None, fetch=None, clock=None):
    # Explicit `now` remains a fixed-time injection for read-only callers such
    # as during_refresh; production uses a fresh observation after each fetch.
    if now is None:
        clock = clock or (lambda: datetime.now(SYDNEY))
        now = clock()
    if not _in_window(day, now):
        return None
    return compare(day, payload, root or schedule.AU_RACING, fetch or _read_live(), now, clock=clock)


def message(report):
    if not report:
        return ''
    notices = []
    if report['stale_runners']:
        labels = [v for v in report.get('races', []) if isinstance(v, str)
                  and re.fullmatch(r"[\w .’'&()\-]{2,90} R[1-9]\d?", v)]
        summary = '、'.join(labels[:6])
        where = f"（{summary}{'等' if len(labels) > 6 else ''}）" if summary else ''
        notices.append(f"官方退出表有 {report['stale_runners']} 匹仍列喺公開名單，"
                       f"影響 {report['affected_races']} 場{where}。請等名單更新。")
    if report['uncertain_meetings']:
        notices.append(f"{report['uncertain_meetings']} 個場地未能完整核對官方退出表。")
    return ' '.join(notices)


if __name__ == "__main__" and sys.argv[1:] == ["--one"]:
    sys.stdout.buffer.write(_download(sys.stdin.buffer.read(512).decode("utf-8")))
