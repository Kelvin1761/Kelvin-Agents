#!/usr/bin/env python3
"""即場賽果：開跑後 5 分鐘逐場抓馬會賽果，抓到就更新「即場形勢」並部署 dashboard.

launchd runs this every minute (com.antigravity.hkjc-wong-choi.live). Outside a race
window it exits at once. For each race of tonight's meeting:

* the start time comes from that race's 排位表 (`時間: 18:40`, Hong Kong time);
* from start + 5 minutes it fetches that race's official result page;
* no result yet (late start, inquiry) -> retry every minute for the first ten
  minutes, then every two minutes, and give up at start + 90 minutes (the 08:30
  postrace run still extracts the full day);
* minutes after the race HKJC posts only a provisional top four (名次・馬號・馬名・
  騎師, no trainer, draw or running positions); that is captured at once, trainer and
  draw filled from tonight's card, and replaced when the full table appears (first
  seen 2026-11-04: R1's full table was still missing 14 minutes after the start);
* each captured race is written to
  `HKJC_Race_Results_Database/_live/<date>.json`, the same per-race shape as
  `fast_extract_results.py`, then the dashboard is redeployed once per tick.

Deliberately NOT part of hkjc_daily_schedule.py: that scheduler shares one global
lock across every mode and alerts on Telegram when a mode is starved, so a job
that wakes every minute would crowd out prerace/postrace. This job has its own
lock, only waits on the dashboard publication lock to deploy, and never sends
Telegram (Kelvin 2026-11-04). The canonical `full_day_results.json` is never
touched: the reflector still owns it, and `hkjc_insights` prefers it per race.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[3]
for path in (PROJECT_ROOT, PROJECT_ROOT / ".agents/skills", PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from wongchoi_paths import HK_RACING  # noqa: E402
from hkjc_live_windows import WINDOWS, next_short_delay  # noqa: E402
from hkjc_meeting_inventory import expected_races  # noqa: E402
from shared_wong_choi.immutable_snapshot import bounded_regular_read  # noqa: E402
from shared_wong_choi.learning_racing_time import parse_hkjc_card  # noqa: E402

HK = ZoneInfo("Asia/Hong_Kong")
FIRST_TRY = timedelta(minutes=5)
FAST_RETRY_UNTIL = timedelta(minutes=15)
FAST_RETRY, SLOW_RETRY = timedelta(minutes=1), timedelta(minutes=2)
GIVE_UP = timedelta(minutes=90)
VENUE_ZH = {"ShaTin": "沙田", "HappyValley": "跑馬地"}
DEPLOY = PROJECT_ROOT / "deploy.sh"
LOG = HERE / "logs" / "live-results.log"


def live_dir() -> Path:
    return Path(HK_RACING) / "HKJC_Race_Results_Database" / "_live"


def log(message: str) -> None:
    line = f"[{datetime.now(HK):%Y-%m-%d %H:%M:%S} HKT] {message}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def meeting_dirs(now: datetime) -> list[Path]:
    """Tonight's meeting, plus yesterday's until its last race has had time to finish."""
    days = {now.date().isoformat(), (now.date() - timedelta(days=1)).isoformat()}
    root = Path(HK_RACING)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and p.name[:10] in days and any(v in p.name for v in VENUE_ZH))


_CARD_RACE = re.compile(r"Race ([1-9][0-9]?) 排位表\.md$")


def race_starts(meeting_dir: Path) -> dict[int, datetime]:
    """Race number -> start time (HK) from each race's 排位表."""
    date.fromisoformat(meeting_dir.name[:10])
    starts: dict[int, datetime] = {}
    seen: set[int] = set()
    for card in sorted(meeting_dir.glob("* Race * 排位表.md")):
        number = _CARD_RACE.search(card.name)
        if not number:
            continue
        race = int(number.group(1))
        if race in seen:
            starts.pop(race, None)
            print(f"{meeting_dir.name} R{race} 排位表重複，略過開跑時間", file=sys.stderr)
            continue
        seen.add(race)
        try:
            raw = bounded_regular_read(card)
            starts[race] = parse_hkjc_card(raw, meeting_dir.name, race).astimezone(HK)
        except (OSError, UnicodeError, ValueError) as exc:
            print(f"{meeting_dir.name} R{race} 排位表時間解析失敗：{exc}", file=sys.stderr)
    return dict(sorted(starts.items()))


def is_official(race: dict | None) -> bool:
    """A real result: at least three placed runners and running positions recorded."""
    if not isinstance(race, dict) or ("provisional" in race and race["provisional"] is not False):
        return False
    rows = (race or {}).get("results") or []
    placed = [r for r in rows if re.match(r"^\d+", str(r.get("pos") or ""))]
    return len(placed) >= 3 and any(str(r.get("running_positions") or "").strip() for r in rows)


def _card(meeting_dir: Path, race: int) -> dict:
    """Horse number -> {horse_name, jockey, trainer, barrier} from that race's Logic.json."""
    horses = _read(meeting_dir / f"Race_{race}_Logic.json").get("horses")
    return horses if isinstance(horses, dict) else {}


def parse_provisional(html: str, card: dict) -> list[dict] | None:
    """The 名次・馬號・馬名・騎師 table HKJC shows before the full result, or None."""
    from bs4 import BeautifulSoup
    from hkjc_benter_stage2 import normalize_horse_name
    from hkjc_result_position import result_position, is_dead_heat
    from hkjc_scratch_status import classify

    if not isinstance(card, dict) or not card:
        return None
    soup = BeautifulSoup(html, "html.parser")
    # A generic rules link may mention an objection. Only invalidate a result
    # with a visible current status, not a navigation heading.
    if re.search(r"(?:正在研訊|研訊中|抗議中|正在審議抗議|本場賽事(?:宣佈|宣布)?(?:無效|取消)|本場(?:有|提出)抗議)",
                 re.sub(r"\s+", "", soup.get_text(" ", strip=True))):
        return None
    for table in soup.find_all("table"):
        rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])] for tr in table.find_all("tr")]
        if not rows or rows[0][:4] != ["名次", "馬號", "馬名", "騎師"]:
            continue
        placed = [r for r in rows[1:] if any(r)]
        if len(placed) < 3 or any(len(r) < 4 for r in placed):
            return None
        results, seen, positions = [], set(), {}
        previous_rank = 0
        withdrawal = re.compile(r"退出|退賽|\b(?:SCRATCHED|WITHDRAWN)\b", re.I)
        for pos, number, name, jockey, *_ in placed:
            rank = result_position(pos)
            if (not re.fullmatch(r"[1-9]\d*", number) or number in seen
                    or rank is None or rank < previous_rank or not name.strip() or not jockey.strip()):
                return None
            horse = card.get(number)
            if not isinstance(horse, dict) or not isinstance(horse.get("horse_name"), str):
                return None
            previous_rank = rank
            original = horse["horse_name"].replace("（", "(").replace("）", ")")
            shown = name.replace("（", "(").replace("）", ")")
            source_codes = re.findall(r"\(([A-Za-z]\d{3})\)", shown)
            card_codes = re.findall(r"\(([A-Za-z]\d{3})\)", original)
            if (any(flag in horse and horse[flag] is not False for flag in ("scratched", "withdrawn"))
                    or classify(horse.get("status")) == "scratched"
                    or withdrawal.search(original) or withdrawal.search(shown)
                    or len(source_codes) > 1 or len(card_codes) > 1
                    or (source_codes and card_codes and source_codes[0].upper() != card_codes[0].upper())
                    or not normalize_horse_name(original)
                    or normalize_horse_name(original) != normalize_horse_name(shown)):
                return None
            seen.add(number)
            positions.setdefault(rank, []).append(pos)
            results.append({"pos": pos, "horse_no": number, "horse_name": name, "jockey": jockey,
                            "trainer": str(horse.get("trainer") or ""), "draw": str(horse.get("barrier") or ""),
                            "running_positions": ""})
        next_rank = 1
        for rank, labels in sorted(positions.items()):
            if rank != next_rank or any(is_dead_heat(label) != (len(labels) > 1) for label in labels):
                return None
            next_rank += len(labels)
        if next_rank <= 3:
            return None
        # The page has not established which remaining card runners started.
        return results
    return None


def fetch_provisional(day: str, race: int, venue_zh: str, meeting_dir: Path) -> dict | None:
    """Same per-race shape as fast_extract_results, flagged provisional; race header rows keep the conditions."""
    from bs4 import BeautifulSoup
    from curl_cffi import requests as cffi_requests
    url = ("https://racing.hkjc.com/racing/information/Chinese/Racing/LocalResults.aspx"
           f"?RaceDate={day.replace('-', '/')}&RaceNo={race}")
    try:
        resp = cffi_requests.get(url, impersonate="chrome120", timeout=30)
    except Exception as exc:  # noqa: BLE001 - network faults are a retry, not a crash
        log(f"{day} R{race} 臨時賽果抓唔到：{exc}")
        return None
    if resp.status_code != 200:
        return None
    results = parse_provisional(resp.text, _card(meeting_dir, race))
    if not results:
        return None
    header = next((t for t in BeautifulSoup(resp.text, "html.parser").find_all("table")
                   if f"第 {race} 場" in t.get_text(" ", strip=True)[:20]), None)
    conditions = [[c.get_text(" ", strip=True) for c in tr.find_all("td")] for tr in header.find_all("tr")] if header else []
    return {"racedate": day, "race_no": race, "venue": venue_zh, "results": results,
            "sectional_times": conditions, "provisional": True}


def due(race: int, start: datetime, progress: dict, now: datetime) -> bool:
    record = progress.get(str(race)) or {}
    if record.get("captured_at") or record.get("gave_up") or now < start + FIRST_TRY:
        return False
    if now > start + GIVE_UP:
        return False
    last = record.get("last_attempt")
    if not last:
        return True
    wait = FAST_RETRY if now < start + FAST_RETRY_UNTIL else SLOW_RETRY
    # A minute of launchd jitter must not turn "every minute" into "every two".
    return now - datetime.fromisoformat(last) >= wait - timedelta(seconds=15)


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def _launch_odds(meeting_dir: Path, day: str, venue: str, *, label: str = "", missing_race: int | None = None) -> None:
    """Start a detached worker; never wait for network, locks or notifications."""
    script = PROJECT_ROOT / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_odds_capture.py"
    cmd = [sys.executable, str(script), "--date", day, "--venue-code",
           "ST" if venue == "ShaTin" else "HV", "--meeting-dir", str(meeting_dir),
           "--live-state", str(live_dir() / f"{day}-{venue}.odds-state.json")]
    cmd += ["--missing-race", str(missing_race)] if missing_race is not None else ["--label", label]
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as output:
            subprocess.Popen(cmd, start_new_session=True, stdout=output, stderr=output)
    except OSError as exc:
        log(f"HKJC odds worker 啟動失敗：{exc}")


def capture_live_odds(meeting_dir: Path, starts: dict[int, datetime], now: datetime, *, queued=None) -> None:
    """Queue due captures; the worker owns locking, state and alerts."""
    if now.tzinfo is None:
        raise ValueError("live odds requires an aware time")
    now = now.astimezone(HK)
    day = meeting_dir.name[:10]
    if day != now.date().isoformat() or os.environ.get("WC_HKJC_ODDS_CAPTURE", "1") == "0":
        return
    venue = next(v for v in VENUE_ZH if v in meeting_dir.name)
    def dispatch(**target):
        if queued is not None:
            key = (meeting_dir, target.get("label"), target.get("missing_race"))
            previous = queued.get(key)
            # A 30-second tick can arrive at +59s and then miss a 60s
            # capture window completely. Workers still enforce deduplication.
            retry = 45 if str(target.get("label", "")).startswith(("live_t1_", "live_t2_")) else 60
            if previous is not None and (now - previous).total_seconds() < retry:
                return
            queued[key] = now
        _launch_odds(meeting_dir, day, venue, **target)

    absent = set()
    for card in meeting_dir.glob("* Race * 排位表.md"):
        number = _CARD_RACE.search(card.name)
        if number and int(number.group(1)) not in starts:
            absent.add(int(number.group(1)))
    if absent:
        # A targeted call or a card added since the original read can supply
        # a partial map. Confirm a real gap before touching the alert state.
        for number in sorted(absent.difference(race_starts(meeting_dir))):
            dispatch(missing_race=number)
    for race, start in starts.items():
        remaining = (start - now).total_seconds()
        for name, lower, upper in WINDOWS:
            if lower <= remaining <= upper:
                dispatch(label=f"live_{name}_R{race}")


def _refresh_live_odds(now, queued):
    """Re-read cards during slow result fetches and dashboard publication."""
    folders = [folder for folder in meeting_dirs(now) if folder.name[:10] == now.date().isoformat()]
    for folder in folders:
        capture_live_odds(folder, race_starts(folder), now, queued=queued)
    return bool(folders)


def _run_live_tick(now, *, clock=None, interval=30, wait=None):
    """Keep checking odds windows while this process owns the live lock.

    launchd cannot start another copy during publication. Only dispatch the
    existing odds workers here. They still own network access and idempotency.
    """
    import threading

    clock = clock or (lambda: datetime.now(HK))
    queued = {}
    if not _refresh_live_odds(now, queued):
        return tick(now, queue_odds=False)
    stop = threading.Event()

    def poll():
        while not stop.wait(interval):
            try:
                _refresh_live_odds(clock(), queued)
            except Exception as exc:
                log(f"HKJC odds window check failed: {exc}")

    worker = threading.Thread(target=poll, name="hkjc-odds-windows")
    worker.start()
    try:
        result = tick(now, queue_odds=False)
    finally:
        stop.set()
        worker.join()
        # The next launch may be a minute away. Cover a window that opened
        # between the final poll and the end of a blocking deploy.
        end = clock()
        if (end - now).total_seconds() >= 1:
            try:
                _refresh_live_odds(end, queued)
            except Exception as exc:
                log(f"HKJC final odds window check failed: {exc}")
    # A one-minute launch interval offers no slack in the 60 s T2/T1
    # windows. Finish the result check first, then bridge at most 22 s.
    # A delayed wake must re-read the card and use the actual clock.
    if os.environ.get("WC_HKJC_ODDS_CAPTURE", "1") != "0":
        try:
            check = clock()
            starts = [start for folder in meeting_dirs(check)
                      if folder.name[:10] == check.astimezone(HK).date().isoformat()
                      for start in race_starts(folder).values()]
            # A very fast tick skips the final refresh. Its last check can
            # straddle the opening of a short window by a few milliseconds.
            checked_at = end if (end - now).total_seconds() >= 1 else now
            if any(lower <= (start - check).total_seconds() <= upper < (start - checked_at).total_seconds()
                   for start in starts for _, lower, upper in WINDOWS):
                _refresh_live_odds(check, queued)
            delay = next_short_delay(starts, check)
            if delay:
                import time
                (wait or time.sleep)(delay)
                _refresh_live_odds(clock(), queued)
        except Exception as exc:
            log(f"HKJC short window check failed: {type(exc).__name__}")
    return result


def tick(now: datetime, *, fetch=None, deploy=None, provisional=None, queue_odds=True) -> dict:
    """One pass over every live meeting; returns what happened (for logs and tests)."""
    if fetch is None:
        from fast_extract_results import extract_race_data as fetch
    provisional = provisional or fetch_provisional
    summary = {"captured": [], "pending": [], "gave_up": [], "deployed": False}
    for meeting_dir in meeting_dirs(now):
        day, venue = meeting_dir.name[:10], next(v for v in VENUE_ZH if v in meeting_dir.name)
        starts = race_starts(meeting_dir)
        if queue_odds:
            capture_live_odds(meeting_dir, starts, now)
        results_path, state_path = live_dir() / f"{day}.json", live_dir() / f"{day}.state.json"
        try:
            results = json.loads(results_path.read_text(encoding="utf-8"))
            if not isinstance(results, dict):
                raise ValueError("live results must be an object")
        except FileNotFoundError:
            results = {}
        except (OSError, ValueError) as exc:
            log(f"{day} 即場賽果讀取失敗，保留原檔並等待重試：{exc}")
            continue
        try:
            progress = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(progress, dict) or any(not isinstance(v, dict) for v in progress.values()):
                raise ValueError("live progress must contain race objects")
        except FileNotFoundError:
            progress = {}
        except (OSError, ValueError) as exc:
            log(f"{day} 即場進度讀取失敗，保留原檔並等待重試：{exc}")
            continue
        changed = False
        for record in progress.values():
            if record.get("captured_at") and record.pop("unparsed_start", None):
                changed = True
        results_changed = False
        try:
            expected = expected_races(meeting_dir)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log(f"{day} 全日場數未能核實：{exc}")
            expected = None
        if type(expected) is int and 0 < expected <= 100:
            for race in range(1, expected + 1):
                record = progress.setdefault(str(race), {})
                if record.get("captured_at"):
                    continue   # 已抓到正式賽果：翌日排位表暫時讀唔到都唔可以追溯剔除
                if race not in starts and not record.get("unparsed_start"):
                    record["unparsed_start"] = now.isoformat()
                    summary["pending"].append(f"{day} R{race}")
                    log(f"{day} R{race} 未能解析開跑時間")
                    changed = True
                elif race in starts and record.pop("unparsed_start", None):
                    changed = True
        for race, start in starts.items():
            record = progress.setdefault(str(race), {})
            if str(race) in results and is_official(results[str(race)]) and not record.get("captured_at"):
                record["captured_at"] = now.isoformat()
                record.pop("unparsed_start", None)
                changed = True
            if now > start + GIVE_UP and not record.get("captured_at") and not record.get("gave_up"):
                record["gave_up"] = now.isoformat()
                summary["gave_up"].append(f"{day} R{race}")
                log(f"{day} R{race} 開跑後 90 分鐘仍未有賽果，交返 postrace 補抓")
                changed = True
            if not due(race, start, progress, now):
                continue
            record["attempts"] = record.get("attempts", 0) + 1
            record["last_attempt"] = now.isoformat()
            race_data = fetch(day, race, VENUE_ZH[venue])
            changed = True
            if is_official(race_data):
                results[str(race)] = race_data
                results_changed = True
                record["captured_at"] = now.isoformat()
                record.pop("unparsed_start", None)
                summary["captured"].append(f"{day} R{race}")
                log(f"{day} R{race} 賽果已抓（第 {record['attempts']} 次，開跑後 {int((now - start).total_seconds() // 60)} 分鐘）")
            elif str(race) in results:
                summary["pending"].append(f"{day} R{race}")
                log(f"{day} R{race} 已有臨時頭四名，等正式賽果，第 {record['attempts']} 次")
            elif (early := provisional(day, race, VENUE_ZH[venue], meeting_dir)):
                results[str(race)] = early
                results_changed = True
                record["provisional_at"] = now.isoformat()
                summary["captured"].append(f"{day} R{race}")
                summary["pending"].append(f"{day} R{race}")
                log(f"{day} R{race} 臨時頭四名已抓（第 {record['attempts']} 次），練馬師／檔位由排位表補；繼續等正式賽果")
            else:
                summary["pending"].append(f"{day} R{race}")
                log(f"{day} R{race} 未有賽果，第 {record['attempts']} 次")
        if results_changed:
            _write(results_path, results)
        if changed:
            _write(state_path, progress)
    if summary["captured"]:
        summary["deployed"] = (deploy or deploy_dashboard)() == 0
    return summary


def deploy_dashboard() -> int:
    """Redeploy so 即場形勢 is rebuilt from the results now on disk; waits on the shared publication lock."""
    from shared_wong_choi.dashboard_publish_lock import inherited_fds, publication_lock
    try:
        with publication_lock():
            run = subprocess.run([str(DEPLOY)], cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=1800,
                                 pass_fds=inherited_fds())
    except (TimeoutError, subprocess.TimeoutExpired, OSError) as exc:
        log(f"dashboard deploy 失敗：{exc}")
        return 1
    log(f"dashboard deploy exit={run.returncode}" + ("" if run.returncode == 0 else f"：{(run.stdout + run.stderr)[-600:]}"))
    if run.returncode == 0:
        for line in (run.stdout + "\n" + run.stderr).splitlines():
            if "賠率" in line and "⚠️" in line:
                log(line.strip())
    return run.returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--now", help="ISO time to act as (testing), e.g. 2026-11-04T18:46:00+08:00")
    args = parser.parse_args(argv)
    now = datetime.fromisoformat(args.now).astimezone(HK) if args.now else datetime.now(HK)
    live_dir().mkdir(parents=True, exist_ok=True)
    with (live_dir() / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # the previous tick is still fetching or deploying
        summary = tick(now) if args.now else _run_live_tick(now)
    if any(summary[k] for k in ("captured", "gave_up")):
        log(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
