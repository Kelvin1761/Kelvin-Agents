#!/usr/bin/env python3
"""sportsbetform 手機版逐駒 200m 分段：parser + 每日抓取（EXP-20261116-19／-20）。

`/mobile/{eventId}/1/` 嘅 Speed 分頁（`mobile-sectional-times`）係**成場** server-render，每場一版就有全場馬
最近 10 仗：名次／馬數、場地、狀況、日期、路程、本駒完成時間，同 6 格 200m 分段（秒 + km/h）。
格名 = 嗰段起點離終點距離：`Fnsh` = 最後 200m、`200m` = 400→200、`400m` = 600→400、`600m` = 800→600、
`800m` = 1000→800、`1000m` = 1200→1000。起步段從來冇記錄。Sportsbet 自己嘅 EARLY／MID／LATE／AVG 摘要
係「抓取嗰刻」嘅 10 仗平均，point-in-time 唔安全，唔好用。

舊賽事頁固定喺賽事日期（EXP-19：370 版 0 行 ≥ 賽日），所以賽後先抓係安全；讀嘅人仍然要只用日期 < 今仗嘅行。

抓取規矩（Kelvin 定，唔好放寬）：每版隔 ≥25 秒、非 200／逾時／內容唔似 Speed 分頁即停、唔重試、
唔用任何繞過偵測手法；03:00 前或者 09:00 後唔開工（避開 22:00 evening job 同 10:00–16:00 refresh）。

    python3 au_mobile_sectionals.py fetch [--days-back 8] [--max-pages 180] [--status STATUS.json]
    python3 au_mobile_sectionals.py fetch --backfill [--max-pages 500] [--status STATUS.json]   # EXP-20261120-87

回填（EXP-20261120-87）：08-05 → 11-05，只抓我哋有 `Race_N_Logic.json` 嘅場次；同一套規矩，排喺每日 forward
抓取之後、同一個 job；09:00 一到即停。每日另存 `_events.json`（AllRacing 場次表）做完整度證據。
    python3 au_mobile_sectionals.py parse PAGE.html
"""
from __future__ import annotations

import argparse
import gzip
import fcntl
import html
import json
import os
import re
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

COLS = ("1000m", "800m", "600m", "400m", "200m", "Fnsh")
API = "https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/Racing/AllRacing/{day}"
PAGE = "https://www.sportsbetform.com.au/mobile/{event_id}/1/"
FORWARD_START = "2026-11-17"      # EXP-20261116-20：之前嘅場次用咗嚟定權重，唔入 forward
DELAY_SECONDS = 25.0
MIN_BYTES = 20000
WINDOW = (3, 9)                   # 只喺 [03:00, 09:00) 開工；中途過咗 09:00 即停
BACKFILL_FROM, BACKFILL_TO = "2026-08-05", "2026-11-05"   # EXP-20261120-87（11-06 起 EXP-19／22 用過，唔回填）
BACKFILL_MAX_PAGES = 500
PRERACE_FETCH = True
PRERACE_MAX_PAGES = 130
SYDNEY = ZoneInfo("Australia/Sydney")
MARKER = 'data-component="mobile-sectional-times"'


# ---------------------------------------------------------------- parse
def _f(x: str):
    x = (x or "").strip()
    if not x or x == "-":
        return None
    try:
        return float(x)
    except ValueError:
        return None


def parse(page: str) -> list[dict]:
    """→ [{number, name, barrier, runs:[{pos, starters, track, condition, date, distance, time, split{}, kmh{}}]}]。"""
    t = re.sub(r"\s+", " ", page)
    i = t.find(MARKER)
    if i < 0:
        return []
    j = t.find('<script id="template-mobile-sectional-times"', i)
    t = t[i:j if j > 0 else len(t)]
    runners = []
    for block in re.split(r'<a class="sectionals__runner"', t)[1:]:
        num = re.search(r'runner-number">([^<]*)<', block)
        info = re.search(r'runner-info">([^<]*)<', block)
        if not info or "{{" in info.group(1):
            continue
        m = re.match(r"\s*(.*?)\s*\((\d+)\)\s*$", html.unescape(info.group(1)))
        name, barrier = (m.group(1), int(m.group(2))) if m else (html.unescape(info.group(1)).strip(), None)
        runs = []
        for row in re.split(r'class="sectionals__event-row"', block)[1:]:
            fin = re.search(r'finishing-num">([^<]*)<.*?finishing-starters">\s*of\s*([^<]*)<', row)
            hdr = re.search(r'event-name">([^<]*)<.*?track-conditions"[^>]*>([^<]*)<.*?'
                            r'event-info-row">\s*(\d\d)/(\d\d)/(\d{4}),\s*(\d+)m,\s*([\d.]+)s', row)
            if not hdr:
                continue
            cols = re.findall(r'speed-label">([^<]+)</div> <div class="sectionals__speed-data">'
                              r'([^<]*)</div> <div class="sectionals__speed-data">([^<]*)<', row)
            seg = {c: (_f(a), _f(b)) for c, a, b in cols if c in COLS}
            runs.append({
                "pos": fin.group(1).strip() if fin else None,
                "starters": _f(fin.group(2)) if fin else None,
                "track": html.unescape(hdr.group(1)).strip(),
                "condition": hdr.group(2).strip(),
                "date": date(int(hdr.group(5)), int(hdr.group(4)), int(hdr.group(3))).isoformat(),
                "distance": int(hdr.group(6)),
                "time": float(hdr.group(7)),
                "split": {c: seg.get(c, (None, None))[0] for c in COLS},
                "kmh": {c: seg.get(c, (None, None))[1] for c in COLS},
            })
        runners.append({"number": int(num.group(1)) if num and num.group(1).strip().isdigit() else None,
                        "name": name, "barrier": barrier, "runs": runs})
    return runners


def own_l600(run: dict) -> float | None:
    """本駒最後 600m 秒數，由 km/h 反推（避開 0.1 秒捨入）；三格唔齊 = None。"""
    from au_sectional_sentinel import tail_placeholder
    if tail_placeholder(run):
        return None
    k = run.get("kmh") or {}
    if not all(k.get(c) for c in ("400m", "200m", "Fnsh")):
        return None
    return sum(200 * 3.6 / k[c] for c in ("400m", "200m", "Fnsh"))


# ---------------------------------------------------------------- storage
def data_root() -> Path:
    env = os.environ.get("WONGCHOI_AU_DATA_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        marker = parent / ".wongchoi_au_data_root"
        if marker.exists():
            return Path(marker.read_text(encoding="utf-8").strip())
    raise FileNotFoundError("搵唔到 AU 資料根（WONGCHOI_AU_DATA_ROOT／.wongchoi_au_data_root）")


def store_dir(root: Path | None = None) -> Path:
    return (root or data_root()) / "AU_Mobile_Sectionals"


def load_day(day: str, root: Path | None = None) -> list[dict]:
    """→ 嗰日已抓嘅每場 {event_id, day, venue, race, runners}。"""
    out = []
    folder = store_dir(root) / day
    for path in sorted(folder.glob("*.json.gz")) if folder.exists() else []:
        try:
            out.append(json.loads(gzip.decompress(path.read_bytes()).decode("utf-8")))
        except Exception as exc:  # damaged gzip/JSON must not stop capture
            print(f"⚠️ 手機分段頁讀取失敗 {path}: {exc}", file=sys.stderr)
            continue
    return out


def load_prerace(day: str, before: datetime, root: Path | None = None) -> list[dict]:
    """讀取嚴格早於截止時間嘅賽前快照；無時區或損壞資料不可信。"""
    if before.tzinfo is None or before.utcoffset() is None:
        raise ValueError("before 必須有時區")
    out = []
    folder = store_dir(root) / "_prerace" / day
    for path in sorted(folder.glob("*.json.gz")):
        try:
            record = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
            captured = datetime.fromisoformat(record["fetched_at"])
            if captured.tzinfo is not None and captured.utcoffset() is not None and captured < before:
                out.append(record)
        except (OSError, ValueError, TypeError, KeyError, EOFError) as exc:
            print(f"⚠️ 賽前分段頁讀取失敗 {path}: {exc}", file=sys.stderr)
    return out


# ---------------------------------------------------------------- backfill scope
def venue_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


def backfill_days(start: str = BACKFILL_FROM, end: str = BACKFILL_TO) -> list[str]:
    d, last, out = date.fromisoformat(start), date.fromisoformat(end), []
    while d <= last:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def analysed_races(day: str, root: Path | None = None) -> set:
    """嗰日我哋有分析嘅場次 {(場地 key, 場號)}（主資料根同 Archive）。"""
    base = root or data_root()
    out = set()
    for folder in list(base.glob(f"{day}*")) + list((base / "Archive").glob(f"{day}*")):
        if not folder.is_dir():
            continue
        venue = re.sub(r"\s+Race\s+\d+-\d+$", "", re.sub(r"^\d{4}-\d{2}-\d{2}[ _]+", "", folder.name))
        for logic in folder.glob("Race_*_Logic.json"):
            m = re.match(r"Race_(\d+)_Logic\.json$", logic.name)
            if m:
                out.add((venue_key(venue), int(m.group(1))))
    return out


def matches_analysed(ev: dict, wanted: set) -> bool:
    """場地名兩邊寫法唔同（「Sandown Hillside」／「Sandown」）：key 互為前綴當同一個場地。"""
    key, race = venue_key(ev.get("venue")), int(ev.get("race") or 0)
    return any(r == race and (key.startswith(k) or k.startswith(key)) for k, r in wanted if k)


# ---------------------------------------------------------------- fetch
def au_events(payload: dict) -> list[dict]:
    """AllRacing → AU 純種馬每場 {event_id, venue, race}。"""
    out = []
    for block in payload.get("dates") or []:
        for section in block.get("sections") or []:
            if section.get("raceType") != "horse":
                continue
            for meeting in section.get("meetings") or []:
                if meeting.get("regionName") != "Australia":
                    continue
                for ev in meeting.get("events") or []:
                    if ev.get("id") and ev.get("raceNumber"):
                        out.append({"event_id": int(ev["id"]), "venue": meeting.get("name") or "",
                                    "race": int(ev["raceNumber"])})
    return out


def result_events(payload: dict) -> tuple[list[dict], int]:
    """AllRacing R = resulted; absent status is unknown, never assumed resulted."""
    events, unknown = [], 0
    for block in payload.get("dates") or []:
        for section in block.get("sections") or []:
            if section.get("raceType") != "horse":
                continue
            for meeting in section.get("meetings") or []:
                if meeting.get("regionName") != "Australia":
                    continue
                for ev in meeting.get("events") or []:
                    if not ev.get("id") or not ev.get("raceNumber"):
                        continue
                    trial_text = " ".join(str(item.get(key) or "") for item in (meeting, ev)
                                          for key in ("name", "eventName", "meetingName", "type", "raceType"))
                    if (meeting.get("isTrial") or ev.get("isTrial")
                            or re.search(r"\btrials?\b", trial_text, re.I)):
                        continue
                    code = ev.get("statusCode")
                    if code not in ("R", "B"):
                        unknown += 1
                    if code == "R":
                        events.append({"event_id": int(ev["id"]), "venue": meeting.get("name") or "",
                                       "race": int(ev["raceNumber"])})
    return events, unknown


def write_coverage(base: Path, day: str, expected: list[dict], unknown: int,
                   started_at: str, interrupted: bool) -> None:
    """Serialize the read/union/write transaction across concurrent fetches."""
    folder = base / "_coverage"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{day}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _write_coverage_locked(base, day, expected, unknown, started_at, interrupted)


def _write_coverage_locked(base: Path, day: str, expected: list[dict], unknown: int,
                           started_at: str, interrupted: bool) -> None:
    dest = base / "_coverage" / f"{day}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = json.loads(dest.read_text(encoding="utf-8"))
        old = previous.get("expected", [])
    except FileNotFoundError:
        old = []
    incoming_empty = not expected  # 今次名單空：唔可以靠舊並集當 100%
    by_id = {int(e["event_id"]): e for e in old + expected}
    expected = sorted(by_id.values(), key=lambda e: e["event_id"])
    records = {r.get("event_id"): r for r in load_day(day, base.parent) if r.get("event_id") in by_id}
    captured = [e for e in expected if e["event_id"] in records]
    missing = [e for e in expected if e["event_id"] not in records]
    runs = [run for record in records.values() for runner in record.get("runners", [])
            for run in runner.get("runs", [])]
    rates = {f"{field}.{col}": (sum((run.get(field) or {}).get(col) is None for run in runs) / len(runs)
                                if runs else None)
             for field in ("split", "kmh") for col in COLS}
    payload = {"day": day, "source": "Sportsbet AllRacing: Australian horse events statusCode=R",
               "unknown_status_count": unknown, "expected_unknown": bool(unknown or incoming_empty or not expected), "expected": expected, "captured": captured,
               "missing": missing, "coverage": len(captured) / len(expected) if expected else None,
               "missing_rates": rates, "missing_rate_denominator": len(runs),
               "missing_rate_scope": "parsed historical runner runs in captured pages",
               "started_at": started_at, "updated_at": datetime.now().isoformat(timespec="seconds"),
               "interrupted": interrupted}
    fd, name = tempfile.mkstemp(dir=dest.parent, prefix=f".{day}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(name, dest)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def in_window(now: datetime) -> bool:
    return WINDOW[0] <= now.hour < WINDOW[1]


def _fetch_prerace(*, day, base, session, polite, now, force_window, log):
    """獨立限額；所有錯誤由呼叫者降級為 log。"""
    def request(url):
        if not force_window and not in_window(now()):
            return None
        polite()
        if not force_window and not in_window(now()):
            return None
        response = session.get(url, timeout=30)
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        return response

    response = request(API.format(day=day))
    if response is None:
        return
    payload = response.json()
    # 與結果清單共用試閘判斷，但當日不按賽果狀態篩選。
    events = []
    for block in payload.get("dates") or []:
        for section in block.get("sections") or []:
            if section.get("raceType") != "horse":
                continue
            for meeting in section.get("meetings") or []:
                if meeting.get("regionName") != "Australia":
                    continue
                for ev in meeting.get("events") or []:
                    trial_text = " ".join(str(item.get(key) or "") for item in (meeting, ev)
                                          for key in ("name", "eventName", "meetingName", "type", "raceType"))
                    if (meeting.get("isTrial") or ev.get("isTrial")
                            or re.search(r"\btrials?\b", trial_text, re.I)):
                        continue
                    if ev.get("id") and ev.get("raceNumber"):
                        events.append({"event_id": int(ev["id"]), "venue": meeting.get("name") or "",
                                       "race": int(ev["raceNumber"])})
    folder = base / "_prerace" / day
    fetched = 0
    for ev in events:
        target = folder / f"{ev['event_id']}.json.gz"
        if target.exists():
            continue
        if fetched >= PRERACE_MAX_PAGES:
            break
        page = request(PAGE.format(event_id=ev["event_id"]))
        if page is None:
            break
        body = page.content or b""
        text = body.decode("utf-8", errors="replace")
        if len(body) < MIN_BYTES or MARKER not in text:
            raise ValueError(f"{ev['event_id']}: invalid page, {len(body)} bytes")
        stamp = now()
        stamp = stamp.replace(tzinfo=SYDNEY) if stamp.tzinfo is None else stamp.astimezone(SYDNEY)
        record = {**ev, "day": day, "fetched_at": stamp.isoformat(timespec="seconds"), "runners": parse(text)}
        data = gzip.compress(json.dumps(record, ensure_ascii=False).encode("utf-8"))
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as handle:
                handle.write(data)
        except FileExistsError:
            continue
        fetched += 1
        log(f"賽前 {day} {ev['venue']} R{ev['race']}")


def fetch(*, days_back: int, max_pages: int, today: date, session, sleep=time.sleep, now=datetime.now,
          root: Path | None = None, force_window: bool = False, log=print, days: list[str] | None = None,
          only_analysed: bool = False, coverage_only: bool = False) -> dict:
    """抓前一日至前 days_back 日（≥ FORWARD_START）未有嘅場次；`days` 畀咗就照呢個清單（回填用）。
    任何非 200／逾時／內容唔啱即停；過咗 09:00 即停。`only_analysed` = 只抓我哋有 Logic 嘅場次。"""
    status = {"started_at": now().isoformat(timespec="seconds"), "fetched": 0, "skipped_existing": 0,
              "days": {}, "state": "ok", "stop_reason": ""}
    if not force_window and not in_window(now()):
        status.update(state="outside_window", stop_reason=f"只喺 {WINDOW[0]:02d}:00–{WINDOW[1]:02d}:00 開工")
        return status
    base = store_dir(root)
    requests_made = 0

    def save_coverage(day, expected, unknown, interrupted):
        try:
            write_coverage(base, day, expected, unknown, status["started_at"], interrupted)
        except Exception as exc:  # coverage is advisory; never interrupt the fetch
            log(f"⚠️ {day} coverage 寫入／讀取失敗: {type(exc).__name__}: {exc}")

    def polite():
        nonlocal requests_made
        if requests_made:
            sleep(DELAY_SECONDS)
        requests_made += 1

    regular_fetch = days is None and not only_analysed and not coverage_only
    if days is None:
        days = [(today - timedelta(days=back)).isoformat() for back in range(1, days_back + 1)]
        days = [d for d in days if d >= FORWARD_START]

    def finish():
        if PRERACE_FETCH and regular_fetch and days:
            try:
                _fetch_prerace(day=today.isoformat(), base=base, session=session, polite=polite,
                               now=now, force_window=force_window, log=log)
            except Exception as exc:
                log(f"⚠️ 賽前手機分段抓取失敗: {type(exc).__name__}: {exc}")
        return status
    for day in days:
        folder = base / day
        wanted = analysed_races(day, root) if only_analysed else None
        if only_analysed and not wanted:
            continue
        listed = folder / "_events.json"
        if only_analysed and listed.exists():
            events = json.loads(listed.read_text(encoding="utf-8"))
            todo = [ev for ev in events if not (folder / f"{ev['event_id']}.json.gz").exists()]
            if not todo:
                status["skipped_existing"] += len(events)
                continue
        if not force_window and not in_window(now()):
            status.update(state="window_closed", stop_reason=f"{WINDOW[1]:02d}:00 時間窗已過")
            return status
        if coverage_only:
            try:
                previous = json.loads((base / "_coverage" / f"{day}.json").read_text(encoding="utf-8"))
                if previous["day"] != day:
                    raise ValueError("coverage 日期不符")
                events = previous["missing"]
                expected, unknown = previous["expected"], previous["unknown_status_count"]
                if not isinstance(events, list) or not isinstance(expected, list):
                    raise ValueError("coverage 名單無效")
                if any(not isinstance(e, dict) or "event_id" not in e for e in events + expected):
                    raise ValueError("coverage 名單項目無效")
            except Exception as exc:  # advisory read failure cannot determine a safe backfill
                log(f"⚠️ {day}: 冇有效 coverage，無法確定缺場: {type(exc).__name__}")
                continue
        else:
            polite()
            try:
                resp = session.get(API.format(day=day), timeout=30)
            except Exception as exc:  # noqa: BLE001 — 任何網絡錯誤都即停
                status.update(state="stopped", stop_reason=f"AllRacing {day}: {type(exc).__name__}")
                return status
            if resp.status_code != 200:
                status.update(state="stopped", stop_reason=f"AllRacing {day}: HTTP {resp.status_code}")
                return status
            try:
                payload = resp.json()
                events = au_events(payload)
                expected, unknown = result_events(payload)
            except ValueError:
                status.update(state="stopped", stop_reason=f"AllRacing {day}: 唔係 JSON")
                return status
        folder.mkdir(parents=True, exist_ok=True)
        if only_analysed:
            events = [ev for ev in events if matches_analysed(ev, wanted)]
            listed.write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
        else:
            save_coverage(day, expected, unknown, True)
        got = 0
        for ev in events:
            target = folder / f"{ev['event_id']}.json.gz"
            if target.exists() or (coverage_only and (folder / f"{ev['event_id']}.html.gz").exists()):
                status["skipped_existing"] += 1
                continue
            if status["fetched"] >= max_pages:
                status.update(state="page_cap", stop_reason=f"每次最多 {max_pages} 版")
                status["days"][day] = got
                return finish()
            if not force_window and not in_window(now()):
                status.update(state="window_closed", stop_reason=f"{WINDOW[1]:02d}:00 時間窗已過")
                status["days"][day] = got
                return status
            polite()
            try:
                page = session.get(PAGE.format(event_id=ev["event_id"]), timeout=30)
            except Exception as exc:  # noqa: BLE001
                status.update(state="stopped", stop_reason=f"{ev['event_id']}: {type(exc).__name__}")
                status["days"][day] = got
                return status
            body = page.content or b""
            text = body.decode("utf-8", errors="replace")
            if page.status_code != 200 or len(body) < MIN_BYTES or MARKER not in text:
                status.update(state="stopped",
                              stop_reason=f"{ev['event_id']}: HTTP {page.status_code}, {len(body)} bytes")
                status["days"][day] = got
                return status
            record = {**ev, "day": day, "fetched_at": now().isoformat(timespec="seconds"), "runners": parse(text)}
            (folder / f"{ev['event_id']}.html.gz").write_bytes(gzip.compress(body))
            target.write_bytes(gzip.compress(json.dumps(record, ensure_ascii=False).encode("utf-8")))
            status["fetched"] += 1
            got += 1
            if not only_analysed:
                save_coverage(day, expected, unknown, True)
            log(f"{day} {ev['venue']} R{ev['race']} {len(record['runners'])} runners")
        status["days"][day] = got
        if not only_analysed:
            save_coverage(day, expected, unknown, False)
    return finish()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--days-back", type=int, default=8)
    f.add_argument("--max-pages", type=int, default=None)
    f.add_argument("--backfill", nargs="?", const="legacy", help="指定最近 7 日賽日只補缺場；不帶日期執行舊回填")
    f.add_argument("--status", default="")
    f.add_argument("--force-window", action="store_true", help="只供人手測試；排程唔好用")
    p = sub.add_parser("parse")
    p.add_argument("page")
    args = ap.parse_args(argv)
    if args.cmd == "parse":
        print(json.dumps(parse(Path(args.page).read_text(encoding="utf-8", errors="replace")), ensure_ascii=False)[:4000])
        return 0
    from curl_cffi import requests  # 同 claw_sportsbet_form 一樣嘅 client

    recent_backfill = bool(args.backfill and args.backfill != "legacy")
    if recent_backfill:
        try:
            age = (date.today() - date.fromisoformat(args.backfill)).days
        except ValueError:
            ap.error("--backfill 日期須為 YYYY-MM-DD")
        if not 1 <= age <= 7:
            ap.error("--backfill 只接受過去 7 日嘅賽日")
    max_pages = args.max_pages or (BACKFILL_MAX_PAGES if args.backfill == "legacy" else 180)
    status = fetch(days_back=args.days_back, max_pages=max_pages, today=date.today(),
                   session=requests.Session(impersonate="chrome120"), force_window=args.force_window,
                   days=[args.backfill] if recent_backfill else backfill_days() if args.backfill else None,
                   only_analysed=args.backfill == "legacy", coverage_only=recent_backfill)
    status["finished_at"] = datetime.now().isoformat(timespec="seconds")
    if args.status:
        Path(args.status).parent.mkdir(parents=True, exist_ok=True)
        Path(args.status).write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False))
    return 0 if status["state"] in ("ok", "page_cap", "outside_window", "window_closed") else 1


if __name__ == "__main__":
    sys.exit(main())
