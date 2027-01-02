#!/usr/bin/env python3
"""HKJC 賽前獨贏／位置賠率快照 —— forward-only，**唔入分析**。

點解要有：HKJC 之前只有賽果頁嗰個最終 `win_odds`（`fast_extract_results.py`、
`extract_results.py`），冇任何帶時間戳嘅賽前賠率。冇呢樣嘢，市場混合、去水、
位置 vs 獨贏一致性、尾段落飛訊號全部冇得測。歷史補唔返，所以只可以由今日起
逐次影低。

來源：bet.hkjc.com 官方投注網自己用緊嘅公開 GraphQL（`GlobalConfig.js` 嘅
`GRAPHQL_URL` = `https://info.cld.hkjc.com/graphql/base-get/`，GET）。唔使登入、
冇 CAPTCHA。⚠️ 個 server 有 query **白名單**：自己寫嘅 query 會回
`WHITELIST_ERROR`，一定要用官方網頁 bundle 入面嗰條 `sp4e_racing_pmPool`
原文，再照網頁咁做 `stripIgnoredCharacters`（graphql-js）。一次請求
（`raceNo: 0`）就攞晒全日每場 WIN + PLA，所以每次快照只係一個 GET。

⚠️ **紅線**：快照寫入 meeting folder 嘅 `HKJC_Odds_History.json`，唔係
`*Facts.md`、唔係 `Race_*_Logic.json`，亦唔喺 prediction snapshot 嘅
`SNAPSHOT_PATTERNS`。`tests/test_hkjc_odds_capture.py` 釘死評分引擎唔准讀佢
—— 市場排序一入分就會主導成個模型（AU 實測 AUC 0.7393 vs 我哋 0.6530），
呢個係產品定位決定，唔可以靜靜咁發生。

⚠️ **追加唔覆蓋**：一個時間點冇用，一連串先睇得出市場點郁。每個快照帶
`captured_at`（ISO，有時區）同 `label`（邊個排程格影嘅）。每場另記投注池狀態；
`pre_race` 只喺 WIN 同 PLA 兩個池都仲係 `START_SELL` 先係 True —— 已經停售
嘅場次個價係開跑後嘅，回測一定要用 `pre_race` 過濾。
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import math
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

GRAPHQL_GET_URL = "https://info.cld.hkjc.com/graphql/base-get/"
ODDS_HISTORY = "HKJC_Odds_History.json"
EXOTIC_SOURCE = "bet.hkjc.com GraphQL sp4e_racing_pmPool (QIN, QPL)"
WIN_HISTORY_LOCK = ".hkjc-odds-history.lock"
EXOTIC_HISTORY = "HKJC_Exotic_Odds_History.json"
EXOTIC_HISTORY_LOCK = EXOTIC_HISTORY + ".lock"
SOURCE = "bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)"
SELLING = "START_SELL"

# 原文抄自 bet.hkjc.com `static/js/main.*.js`（2026-10-14）。白名單比對嘅係
# strip 之後嘅 token 序列，所以縮排無所謂，但**欄位同次序一個都唔可以改**。
PM_POOL_QUERY = """
      query sp4e_racing_pmPool($date: String, $venueCode: String, $oddsTypes: [OddsType], $raceNo: Int) {
          raceMeetings(date: $date, venueCode: $venueCode)
          {
            pmPools(oddsTypes: $oddsTypes, raceNo: $raceNo) {
              id
              status
              sellStatus
              oddsType
              lastUpdateTime
              oddsLastUpdateTime
              guarantee
              minTicketCost
              name_en
              name_ch
              leg {
                number
                races
              }
              cWinSelections {
                composite
                name_ch
                name_en
                starters
              }
              oddsNodes {
                combString
                oddsValue
                hotFavourite
                oddsDropValue
                bankerOdds {
                  combString
                  oddsValue
                }
              }
            }
          }
      }
"""

_TOKEN = re.compile(
    r'\.\.\.|[!$&():=@\[\]{}|]|[_A-Za-z][_0-9A-Za-z]*|-?\d+(?:\.\d+)?|"(?:[^"\\]|\\.)*"'
)
_PUNCT = re.compile(r'\.\.\.|[!$&():=@\[\]{}|]')


class OddsCaptureError(RuntimeError):
    """抓唔到／回應唔啱。呼叫者要當失敗報，但唔可以拖冧預測 pipeline。"""


class HistoryMeetingMismatch(OddsCaptureError, ValueError):
    """現有歷史檔屬於另一個日期／場地。只係呢個場次失敗；原檔唔會被改。

    同時係 `OddsCaptureError`（WIN/PLA 路徑、CLI `main` 照舊當抓價失敗處理）
    同 `ValueError`（組合池路徑原本就拋 ValueError）。
    """


def ensure_history_meeting(path: Path, doc, race_date: str, venue_code: str) -> None:
    """追加之前核現有檔嘅 `date`／`venue_code`；兩個欄冇嘅（舊檔）就照舊放行。"""
    if not isinstance(doc, dict):
        return
    existing = {"date": doc.get("date") if "date" in doc else None,
                "venue_code": doc.get("venue_code") if "venue_code" in doc else None}
    bad = []
    if "date" in doc and doc["date"] != race_date:
        bad.append("date")
    if "venue_code" in doc and str(doc["venue_code"]).upper() != str(venue_code).upper():
        bad.append("venue_code")
    if bad:
        raise HistoryMeetingMismatch(
            f"{path.name} 屬於另一個場次，拒絕追加（檔案 date={existing['date']!r} "
            f"venue_code={existing['venue_code']!r}；今次 date={race_date!r} "
            f"venue_code={venue_code!r}；唔符：{'、'.join(bad)}）")


def strip_ignored(source: str) -> str:
    """graphql-js `stripIgnoredCharacters` 嘅最小版本（夠用於冇 block string 嘅 query）。

    逗號同空白係 ignored token；兩個非標點 token 之間先需要一個空格。
    """
    out: list[str] = []
    prev_word = False
    for token in _TOKEN.findall(source.replace(",", " ")):
        word = not _PUNCT.fullmatch(token)
        if prev_word and (word or token == "..."):
            out.append(" ")
        out.append(token)
        prev_word = word
    return "".join(out)


def build_url(race_date: str, venue_code: str) -> str:
    variables = {"date": race_date, "venueCode": venue_code.upper(),
                 "raceNo": 0, "oddsTypes": ["WIN", "PLA"]}
    return GRAPHQL_GET_URL + "?" + urllib.parse.urlencode({
        "query": strip_ignored(PM_POOL_QUERY),
        "variables": json.dumps(variables, separators=(",", ":")),
    })


def _http_get(url: str, timeout: float = 20.0) -> bytes:
    request = urllib.request.Request(url, headers={
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": "https://bet.hkjc.com",
        "Referer": "https://bet.hkjc.com/",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def fetch_pools(race_date: str, venue_code: str, *,
                getter: Callable[[str], bytes] | None = None) -> dict:
    """一個 GET → 原始 GraphQL payload。任何問題都拋 `OddsCaptureError`。"""
    try:
        raw = (getter or _http_get)(build_url(race_date, venue_code))
    except Exception as exc:  # noqa: BLE001 — 網絡層任何錯都係「抓唔到」
        raise OddsCaptureError(f"HTTP 失敗：{type(exc).__name__}: {exc}") from exc
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError, ValueError, zlib.error) as exc:
            raise OddsCaptureError(f"gzip 回應損壞：{type(exc).__name__}") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise OddsCaptureError(f"回應唔係 JSON：{raw[:120]!r}") from exc
    if payload.get("errors"):
        # WHITELIST_ERROR = 官方網頁改咗 query，要重新由 bundle 抄過。
        message = "; ".join(str(e.get("message")) for e in payload["errors"])
        raise OddsCaptureError(f"GraphQL 錯誤：{message}")
    return payload


def _price(value) -> float | None:
    try:
        price = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def parse_pools(payload: dict) -> dict[str, dict]:
    """→ `{場號: {"runners": {馬號: {"win", "place"}}, "scratched", 池狀態...}}`。

    馬號用 `int` 再轉 str（`"01"` → `"1"`），同 Logic 嘅馬號一致。賠率唔係數字
    （`SCR` 等）就當退出，唔會寫一個假價。
    """
    meetings = ((payload.get("data") or {}).get("raceMeetings")) or []
    if not isinstance(meetings, list) or len(meetings) > 1:
        raise OddsCaptureError("回應有多過一個賽事日，分唔到場地")
    races: dict[str, dict] = {}
    for meeting in meetings:
        for pool in (meeting or {}).get("pmPools") or []:
            kind = {"WIN": "win", "PLA": "place"}.get(str(pool.get("oddsType")))
            legs = ((pool.get("leg") or {}).get("races")) or []
            if kind is None or len(legs) != 1:
                continue
            race = races.setdefault(str(int(legs[0])), {"runners": {}, "scratched": []})
            if f"{kind}_status" in race:
                raise OddsCaptureError(f"R{int(legs[0])} {pool.get('oddsType')} 池重複")
            race[f"{kind}_status"] = pool.get("sellStatus") or pool.get("status")
            race[f"{kind}_updated"] = pool.get("oddsLastUpdateTime") or pool.get("lastUpdateTime")
            for node in pool.get("oddsNodes") or []:
                comb = str(node.get("combString") or "").strip()
                if not comb.isdigit():
                    continue
                horse = str(int(comb))
                price = _price(node.get("oddsValue"))
                if price is None:
                    if horse not in race["scratched"]:
                        race["scratched"].append(horse)
                    continue
                race["runners"].setdefault(horse, {})[kind] = price
    for race in races.values():
        race["scratched"] = sorted(race["scratched"], key=int)
        for horse in race["scratched"]:
            race["runners"].pop(horse, None)
        race["pre_race"] = (race.get("win_status") == SELLING
                            and race.get("place_status") == SELLING)
    return {k: races[k] for k in sorted(races, key=int) if races[k]["runners"]}


def _atomic_write(path: Path, payload: dict) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _write_snapshot_unlocked(meeting_dir: Path, *, race_date: str, venue: str, venue_code: str,
                   races: dict[str, dict], label: str,
                   captured_at: datetime | None = None) -> Path:
    """追加一個快照入 `HKJC_Odds_History.json`。舊快照永遠唔會被改寫。"""
    path = meeting_dir / ODDS_HISTORY
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("snapshots"), list):
            raise ValueError("bad shape")
    except FileNotFoundError:
        doc = None
    except (OSError, ValueError) as exc:
        # 壞檔唔可以默默覆蓋 —— 嗰度可能有幾日嘅歷史。改名留證，再開新檔。
        backup = path.with_name(f"{path.name}.corrupt-{datetime.now(ZoneInfo('Asia/Hong_Kong')):%Y%m%dT%H%M%S}")
        os.replace(path, backup)
        print(f"⚠️ {path.name} 讀唔到（{exc}），已移去 {backup.name}", file=sys.stderr)
        doc = None
    else:
        ensure_history_meeting(path, doc, race_date, venue_code)
    if doc is None:
        doc = {
            "schema_version": 1,
            "platform": "hkjc",
            "date": race_date,
            "venue": venue,
            "venue_code": venue_code,
            "source": SOURCE,
            "scoring_input": False,
            "snapshots": [],
        }
    target = re.fullmatch(r"live_t(?:1|2|5|10|30)_R([1-9]\d*)", label)
    if target and any(s.get("label") == label and target.group(1) in (s.get("races") or {})
                      for s in doc["snapshots"] if isinstance(s, dict)):
        return path
    at = captured_at or datetime.now().astimezone()
    doc["snapshots"].append({
        "captured_at": at.isoformat(timespec="microseconds"),
        "label": label,
        "races": races,
    })
    meeting_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, doc)
    return path


def write_snapshot(meeting_dir: Path, *, race_date: str, venue: str, venue_code: str,
                   races: dict[str, dict], label: str,
                   captured_at: datetime | None = None) -> Path:
    """Serialize history read/append/write across lineup and live processes."""
    meeting_dir.mkdir(parents=True, exist_ok=True)
    with (meeting_dir / WIN_HISTORY_LOCK).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _write_snapshot_unlocked(meeting_dir, race_date=race_date, venue=venue,
                                        venue_code=venue_code, races=races, label=label,
                                        captured_at=captured_at)


def _capture_win_meeting(meeting_dir: Path, *, race_date: str, venue: str, venue_code: str,
                    label: str, getter: Callable[[str], bytes] | None = None,
                    captured_at: datetime | None = None) -> dict:
    """抓一次、寫一次。→ `{"status": "ok"|"not_open", ...}`；失敗拋 `OddsCaptureError`。

    `not_open` = 投注池未開（通常係賽前一日太早）；`closed` = 全日每場都已停售
    （賽後）。兩者都唔寫檔、唔當失敗 —— 收市價賽果頁已經有，唔使重複影。
    """
    races = parse_pools(fetch_pools(race_date, venue_code, getter=getter))
    target = re.fullmatch(r"live_t(?:1|2|5|10|30)_R([1-9]\d*)", label)
    if target:
        race = races.get(target.group(1), {})
        runners = race.get("runners", {}).values()
        if (not race.get("pre_race") or not any(r.get("win") for r in runners)
                or not any(r.get("place") for r in race.get("runners", {}).values())):
            raise OddsCaptureError(f"R{target.group(1)} WIN/PLA unavailable")
    if not races:
        return {"status": "not_open", "races": 0, "runners": 0, "pre_race_races": 0}
    if not any(r["pre_race"] for r in races.values()):
        return {"status": "closed", "races": len(races), "runners": 0, "pre_race_races": 0}
    path = write_snapshot(meeting_dir, race_date=race_date, venue=venue,
                          venue_code=venue_code, races=races, label=label,
                          captured_at=captured_at)
    return {
        "status": "ok",
        "races": len(races),
        "runners": sum(len(r["runners"]) for r in races.values()),
        "pre_race_races": sum(1 for r in races.values() if r["pre_race"]),
        "selling_race_numbers": [n for n, r in races.items() if r["pre_race"]],
        "path": str(path),
    }


def live_worker(args) -> int:
    """One meeting lock protects worker state and prevents overlapping network calls."""
    daily = Path(__file__).resolve().parents[2] / "hkjc_daily_auto"
    sys.path.insert(0, str(daily))
    from hkjc_daily_schedule import capture_prerace_odds, notify, log
    args.live_state.parent.mkdir(parents=True, exist_ok=True)
    lock_path = args.live_state.with_suffix(".lock")
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        try:
            state = json.loads(args.live_state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        venue = "ShaTin" if args.venue_code.upper() == "ST" else "HappyValley"
        if args.missing_race is not None:
            missing = state.setdefault("missing_start_times", {})
            key = str(args.missing_race)
            if key not in missing:
                message = f"HKJC {args.date} {venue} R{key} 排位表缺開跑時間，未能安排臨場抓價，請補抓排位表。"
                log(f"WARNING: {message}")
                missing[key] = datetime.now().astimezone().isoformat()
                _atomic_write(args.live_state, state)
                notify(f"⚠️ {message}")
            return 0
        done = state.setdefault("live_odds_done", {})
        if args.label in done:
            return 0
        meeting = {"date": args.date, "venue": venue, "course": args.venue_code.upper()}
        result = capture_prerace_odds(state, args.live_state, meeting, args.meeting_dir,
                                      args.label, capture=capture_meeting)
        if result.get("status") == "ok":
            done[args.label] = datetime.now().astimezone().isoformat()
            _atomic_write(args.live_state, state)
        else:
            return 1
    # WIN/PLA capture is complete and its worker lock has been released.
    # A slow or broken optional feed must never make live collection retry.
    current = re.fullmatch(r"live_t(?:1|2|5|10)_R([1-9]\d*)", args.label)
    if current and args.meeting_dir.name == f"{args.date}_{venue}":
        try:
            from hkjc_exotic_shadow import seal_live_prices
            status = seal_live_prices(args.meeting_dir, current.group(1))
        except Exception as exc:
            status = f"error:{type(exc).__name__}"
        if status not in {"early", "unchanged", "unavailable"}:
            print(f"HKJC Q/QP {args.date} {venue} {args.label} {status}", file=sys.stderr)
    return 0


def parse_exotic_pools(payload: dict, *, unpadded=False) -> dict[str, dict]:
    """保留原始組合及兩個池更新時間；無效價格不寫入。"""
    races: dict[str, dict] = {}
    meetings = (payload.get("data") or {}).get("raceMeetings") or []
    if not isinstance(meetings, list) or len(meetings) > 1:
        raise ValueError("ambiguous exotic meeting")
    for meeting in meetings:
        for pool in (meeting or {}).get("pmPools") or []:
            kind = pool.get("oddsType")
            legs = (pool.get("leg") or {}).get("races") or []
            if kind not in ("QIN", "QPL") or len(legs) != 1:
                continue
            if not isinstance(legs, list) or not re.fullmatch(r"[1-9][0-9]*", str(legs[0])):
                raise ValueError("invalid race leg")
            race_no = str(legs[0])
            if kind in races.get(race_no, {}):
                raise ValueError("duplicate exotic pool")
            prices, seen = {}, set()
            for node in pool.get("oddsNodes") or []:
                comb = str(node.get("combString") or "").strip()
                if unpadded:
                    comb = re.sub(r"\s*[,/-]\s*", ",", comb)
                if not re.fullmatch(r"[0-9]+,[0-9]+", comb):
                    continue
                horses = sorted(map(int, comb.split(",")))
                if horses[0] < 1 or horses[0] == horses[1]:
                    continue
                comb = ",".join(str(h) if unpadded else f"{h:02d}" for h in horses)
                if comb in seen:
                    raise ValueError("duplicate exotic combination")
                seen.add(comb)
                price = _price(node.get("oddsValue"))
                if price is not None and price > 1:
                    prices[comb] = price
            races.setdefault(race_no, {})[kind] = {
                "status": pool.get("sellStatus") or pool.get("status"),
                "lastUpdateTime": pool.get("lastUpdateTime"),
                "oddsLastUpdateTime": pool.get("oddsLastUpdateTime"),
                "odds": prices,
            }
    return dict(sorted(races.items(), key=lambda item: int(item[0])))


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _bad_number(value):
    raise ValueError("non-finite JSON number")


def read_observation(path: Path):
    """Retain the exact bytes for a last check before replacing a derived view."""
    skills = str(Path(__file__).resolve().parents[3])
    if skills not in sys.path:
        sys.path.insert(0, skills)
    from shared_wong_choi.immutable_snapshot import bounded_regular_read
    raw = bounded_regular_read(path)
    return raw, json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_bad_number)


def exotic_identity(day, venue, code):
    if ({"ST": "ShaTin", "HV": "HappyValley"}.get(code) != venue
            or not venue or datetime.fromisoformat(day).date().isoformat() != day):
        raise ValueError("invalid exotic meeting")
    return {"schema_version": 1, "platform": "hkjc", "date": day,
            "venue": venue, "venue_code": code, "source": EXOTIC_SOURCE,
            "scoring_input": False}


def check_exotic_history(doc, identity):
    if (not isinstance(doc, dict) or not isinstance(doc.get("snapshots"), list)
            or any(type(doc.get(k)) is not type(v) or doc.get(k) != v
                   for k, v in identity.items())):
        raise ValueError("unverified exotic odds history")


def append_exotic_snapshot(meeting_dir: Path, identity, snapshot):
    """Both collectors serialize on the same lock. Never relabel an older file."""
    path = meeting_dir / EXOTIC_HISTORY
    meeting_dir.mkdir(parents=True, exist_ok=True)
    with (meeting_dir / EXOTIC_HISTORY_LOCK).open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            _, doc = read_observation(path)
            ensure_history_meeting(path, doc, identity["date"], identity["venue_code"])
            check_exotic_history(doc, identity)
        except FileNotFoundError:
            doc = {**identity, "snapshots": []}
        label = snapshot.get("label", "")
        target = re.fullmatch(r"live_t(?:1|2|5|10|30)_R([1-9]\d*)", label)
        race = (snapshot.get("races") or {}).get(target.group(1)) if target else None
        if race:
            # 只同「同標籤、有呢場」嘅最近一張比較：A→B→A 時最後嗰張 A 仍要記低。
            previous = [s for s in doc["snapshots"]
                        if isinstance(s, dict) and s.get("label") == label
                        and (s.get("races") or {}).get(target.group(1)) is not None]
            if previous and (previous[-1].get("races") or {}).get(target.group(1)) == race:
                return path
        doc["snapshots"].append(snapshot)
        _atomic_write(path, doc)
        return path


def capture_exotic_meeting(meeting_dir: Path, *, race_date: str, venue: str,
                           venue_code: str, label: str | None,
                           getter: Callable[[str], bytes] | None = None,
                           captured_at: datetime | None = None) -> Path | None:
    variables = {"date": race_date, "venueCode": venue_code.upper(),
                 "raceNo": 0, "oddsTypes": ["QIN", "QPL"]}
    url = GRAPHQL_GET_URL + "?" + urllib.parse.urlencode({
        "query": strip_ignored(PM_POOL_QUERY),
        "variables": json.dumps(variables, separators=(",", ":")),
    })
    payload = fetch_pools(race_date, venue_code,
                          getter=lambda _url: getter(url) if getter else _http_get(url, timeout=10.0))
    at = captured_at or datetime.now().astimezone()
    races = parse_exotic_pools(payload, unpadded=label is None)
    if not races:
        if label is None:
            raise ValueError("no exotic pools in response")
        return
    snapshot = {"captured_at": at.isoformat(timespec="microseconds"),
                "races": races}
    if label is not None:
        snapshot["label"] = label
    return append_exotic_snapshot(meeting_dir, exotic_identity(race_date, venue, venue_code.upper()), snapshot)


def capture_meeting(meeting_dir: Path, *, race_date: str, venue: str, venue_code: str,
                    label: str, getter: Callable[[str], bytes] | None = None,
                    captured_at: datetime | None = None) -> dict:
    kwargs = dict(race_date=race_date, venue=venue, venue_code=venue_code,
                  label=label, getter=getter, captured_at=captured_at)
    try:
        result = _capture_win_meeting(meeting_dir, **kwargs)
        if result.get('status') == 'ok' and getter is None:
            import subprocess
            preview = Path(__file__).resolve().parents[2] / 'hkjc_daily_auto/hkjc_benter_preview.py'
            try:
                subprocess.Popen([sys.executable, str(preview), '--worker', str(meeting_dir.parent)],
                                 start_new_session=True, stdout=subprocess.DEVNULL)
            except OSError as exc:
                print(f'⚠️ Benter preview 啟動失敗：{exc}', file=sys.stderr)
        return result
    finally:
        try:
            capture_exotic_meeting(meeting_dir, **kwargs)
        except Exception as exc:  # 組合價失敗不改變 WIN／PLA 結果
            print(f"⚠️ 組合賠率抓取失敗：{type(exc).__name__}: {exc}", file=sys.stderr)

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--venue-code", required=True, choices=("ST", "HV", "st", "hv"))
    parser.add_argument("--meeting-dir", type=Path, required=True)
    parser.add_argument("--label", default="manual")
    parser.add_argument("--live-state", type=Path)
    parser.add_argument("--missing-race", type=int)
    args = parser.parse_args(argv)
    if args.live_state is not None:
        return live_worker(args)
    code = args.venue_code.upper()
    try:
        result = capture_meeting(
            args.meeting_dir, race_date=args.date,
            venue="ShaTin" if code == "ST" else "HappyValley",
            venue_code=code, label=args.label)
    except OddsCaptureError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
