#!/usr/bin/env python3
"""Paper ledger primitives; callers verify public projection and source evidence.

Hashes prove integrity, not publication or original capture time.
"""

import fcntl
import hashlib
import json
import math
import re
import gzip
import zlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[4]
for _directory in (_ROOT, _ROOT / ".agents/skills/shared_wong_choi"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

from leader_gap import classify_gap
from hkjc_jackpot_capture import VENUE as HKJC_VENUES
from hkjc_racing_engine.career import classify_finish_status


def _hkjc_meeting(value):
    """Use the shared HKJC venue aliases; reject unknown meeting names."""
    if not isinstance(value, str):
        raise ValueError("invalid meeting")
    names = "|".join(re.escape(name) for name in sorted(HKJC_VENUES, key=len, reverse=True))
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[_ ](" + names + r")(?: \((?:Kelvin|Heison)\))?", value)
    if not match:
        raise ValueError("invalid meeting")
    datetime.fromisoformat(match[1])
    venue = {"沙田": "ShaTin", "跑馬地": "HappyValley"}[HKJC_VENUES[match[2]]]
    return match[1], venue


def _time(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("timezone required")
    return parsed


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _read(handle):
    handle.seek(0)
    previous = "0" * 64
    events = []
    for line in handle:
        event = json.loads(line)
        body = event["body"]
        if event["previous"] != previous or event["sha256"] != _digest({"previous": previous, "body": body}):
            raise ValueError("ledger checksum or chain mismatch")
        previous = event["sha256"]
        events.append(body)
    return events, previous



def read_events(path):
    """Read a complete chain while excluding concurrent appends."""
    with Path(path).open(encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        try:
            return _read(handle)[0]
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _append(path, body, *, check_start=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        events, previous = _read(handle)
        existing = [x for x in events if x["key"] == body["key"] and x["kind"] == body["kind"]]
        if existing:
            prior = json.loads(json.dumps(existing[0]))
            current = json.loads(json.dumps(body))
            if body["kind"] == "seal":
                prior["candidate"].pop("published_at", None)
                current["candidate"].pop("published_at", None)
            elif body["kind"] == "settlement":
                prior["result"].pop("result_at", None)
                current["result"].pop("result_at", None)
            if prior != current:
                raise ValueError("conflicting immutable event")
            return False
        if body["kind"] in ("settlement", "public_observation") and not any(
                x["key"] == body["key"] and x["kind"] == "seal" for x in events):
            raise ValueError("missing seal")
        if check_start and body.get("kind") == "seal" and datetime.now(timezone.utc) >= _time(body["candidate"]["start"]):
            raise ValueError("race started while waiting for ledger lock")
        record = {"previous": previous, "body": body}
        record["sha256"] = _digest(record)
        handle.seek(0, os.SEEK_END)
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
        return True


def _runners(rows):
    result = {}
    for row in rows:
        no = str(row["no"]).strip()
        name = row["name"].strip()
        if not no or not name or no in result or name in result.values():
            raise ValueError("ambiguous runner")
        result[no] = name
    if len(result) < 2:
        raise ValueError("insufficient runners")
    return result


def _prototype_seal(path, candidate, now, *, enforce_clock=False):
    """Prototype only: accepts normalized evidence, NOT source authentication."""
    if candidate["platform"] not in ("au", "hkjc"):
        raise ValueError("unknown platform")
    now = _time(now)
    start = _time(candidate["start"])
    score_at = _time(candidate["score_at"])
    published = _time(candidate["published_at"])
    if not score_at <= published <= now < start:
        raise ValueError("late, future or unordered score evidence")
    runners = _runners(candidate["runners"])
    first, second = str(candidate["leader"]), str(candidate["second"])
    if first == second or first not in runners or second not in runners:
        raise ValueError("invalid picks")
    gap = classify_gap(candidate["leader_score"], candidate["second_score"], candidate["platform"])
    if gap["category"] != "clear":
        raise ValueError("leader gap below threshold")
    if candidate["platform"] == "au":
        quote_at = _time(candidate["quote_at"])
        price = float(candidate["price"])
        if not score_at <= quote_at <= now or quote_at >= start or not math.isfinite(price) or price <= 1:
            raise ValueError("invalid preoff fixed win quote")
    if not candidate.get("source_sha256") or len(candidate["source_sha256"]) != 64:
        raise ValueError("missing source checksum")
    body = {"kind": "seal", "key": candidate["key"], "candidate": candidate, "gap": gap}
    if not isinstance(candidate["key"], str) or not candidate["key"].strip():
        raise ValueError("missing identity")
    return _append(path, body, check_start=enforce_clock)


def _prototype_settle(path, key, result):
    """Prototype: result must already be independently authenticated externally."""
    events = read_events(path)
    seals = [e for e in events if e["kind"] == "seal" and e["key"] == key]
    if len(seals) != 1:
        raise ValueError("missing or ambiguous seal")
    candidate = seals[0]["candidate"]
    if _time(result["result_at"]) < _time(candidate["start"]):
        raise ValueError("result predates start")
    if len(result.get("source_sha256", "")) != 64:
        raise ValueError("missing result checksum")
    expected = _runners(candidate["runners"])
    actual = _runners(result["runners"])
    if actual != expected:
        raise ValueError("runner identity change: withhold until verified")
    winner = str(result.get("winner", ""))
    status = result["status"]
    if status == "void":
        pnl = 0.0
    elif status == "final" and winner in expected:
        if winner != str(candidate["leader"]):
            pnl = -1.0
        elif candidate["platform"] == "au":
            pnl = float(candidate["price"]) - 1
        else:
            dividend = float(result["dividend_per_10"])
            if not math.isfinite(dividend) or dividend < 10:
                raise ValueError("missing or invalid official dividend")
            pnl = dividend / 10 - 1
    else:
        raise ValueError("unknown or incomplete result")
    return _append(path, {"kind": "settlement", "key": key, "result": result, "pnl": pnl})


def seal_hkjc(path, meeting, race, expected_manifest_sha256, expected_leader):
    """Seal a just-published HKJC pick from the verified immutable snapshot.

    Caller invokes immediately after successful publication with the actual
    manifest digest and published leader, which are checked against the source.
    No quote is used; the settlement price must later be an official dividend.
    """
    import hkjc_benter_stage2 as stage2
    from wongchoi_paths import hkjc_prediction_snapshot_dir

    meeting = Path(meeting)
    day, _ = _hkjc_meeting(meeting.name)
    race = int(race)
    if race < 1:
        raise ValueError("invalid race")
    key = f"hkjc:{meeting.name}:{race}"
    if Path(path).exists():
        previous = read_events(path)
        existing = [e for e in previous if e["kind"] == "seal" and e["key"] == key]
        if existing:
            old = existing[0]["candidate"]
            if old["source_sha256"] == expected_manifest_sha256 and old["leader"] == str(expected_leader):
                return False
            raise ValueError("conflicting published selection")
    snapshot_root = hkjc_prediction_snapshot_dir(meeting)
    now = datetime.now(timezone.utc)
    candidates = stage2.scoring_candidates(snapshot_root, as_of=now).get(race, [])
    matches = [
        item for item in candidates if hashlib.sha256(item[3].read_bytes()).hexdigest() == expected_manifest_sha256
    ]
    if len(matches) != 1:
        raise ValueError("missing or ambiguous verified published snapshot")
    created, start, logic, manifest, logic_bytes = matches[0]
    if now >= start or start.astimezone(stage2.HK).date().isoformat() != day:
        raise ValueError("race already started or date mismatch")
    data = json.loads(logic_bytes)
    horses = data.get("horses") or {}
    runners = []
    ranked = []
    for no, horse in horses.items():
        auto = horse.get("python_auto") or {}
        name = horse.get("horse_name")
        rank = auto.get("rank")
        score = auto.get("ability_score")
        if (not name or isinstance(rank, bool) or not isinstance(rank, int)
                or type(score) not in (int, float) or not math.isfinite(score)):
            raise ValueError("missing ranked scoring runner")
        runners.append({"no": str(no), "name": name})
        ranked.append((rank, str(no), float(score)))
    _runners(runners)
    ranked.sort()
    if [x[0] for x in ranked] != list(range(1, len(ranked) + 1)):
        raise ValueError("ambiguous published rankings")
    if ranked[0][1] != str(expected_leader):
        raise ValueError("published leader mismatch")
    if any(a[2] < b[2] for a, b in zip(ranked, ranked[1:])):
        raise ValueError("rank and displayed score disagree")
    now = datetime.now(timezone.utc)
    candidate = {
        "key": key,
        "platform": "hkjc",
        "start": start.isoformat(),
        "score_at": created.isoformat(),
        "published_at": now.isoformat(),
        "leader": ranked[0][1],
        "second": ranked[1][1],
        "leader_score": ranked[0][2],
        "second_score": ranked[1][2],
        "runners": runners,
        "source_sha256": expected_manifest_sha256,
        "source_path": str(manifest.resolve()),
        "race": race,
        "meeting": meeting.name,
    }
    return _prototype_seal(path, candidate, now.isoformat(), enforce_clock=True)



def _verified_hkjc_page(result_path, race, day, venue, number):
    """Reparse bounded retained official HTML; JSON verification flags alone prove nothing."""
    from bs4 import BeautifulSoup
    extractor = _ROOT / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts"
    if str(extractor) not in sys.path:
        sys.path.insert(0, str(extractor))
    import fast_extract_results as official

    digest = race.get("result_page_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("missing official result page digest")
    directory = Path(result_path).parent / "_official_results"
    source = directory / (digest + ".html.gz")
    if directory.is_symlink() or source.is_symlink() or not source.is_file():
        raise ValueError("official result page unavailable")
    try:
        with gzip.open(source, "rb") as handle:
            raw = handle.read(6 * 1024 * 1024 + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError("official result page unreadable") from exc
    if len(raw) > 6 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("official result page invalid")
    html = raw.decode("utf-8")
    soup = BeautifulSoup(html, "html.parser")
    if not official._page_identity(soup, day, number, venue):
        raise ValueError("official result page identity mismatch")
    table = soup.find("table", class_="f_tac")
    if table is None:
        raise ValueError("official results table missing")
    observed = []
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td")
        if len(cells) >= 3 and cells[1].get_text(strip=True).isdigit():
            observed.append((cells[0].get_text(strip=True), cells[1].get_text(strip=True), cells[2].get_text(strip=True)))
    claimed = [(str(row.get("pos", "")).strip(), str(row.get("horse_no", "")).strip(),
                str(row.get("horse_name", "")).strip()) for row in race.get("results") or []]
    if not observed or observed != claimed:
        raise ValueError("official result rows mismatch")
    official_pools = official._verified_dividends(html, race["results"])
    if not official_pools.get("WIN") or official_pools["WIN"] != (race.get("dividends") or {}).get("WIN"):
        raise ValueError("official WIN dividend mismatch")
    return digest

def settle_hkjc(path, key, result_path):
    """Consume verified official HKJC WIN dividend JSON; leave uncertain races pending."""
    import hkjc_benter_stage2 as stage2
    from hkjc_result_position import result_position

    events = read_events(path)
    matches = [e for e in events if e["kind"] == "seal" and e["key"] == key]
    if len(matches) != 1 or matches[0]["candidate"]["platform"] != "hkjc":
        raise ValueError("missing HKJC seal")
    candidate = matches[0]["candidate"]
    data = Path(result_path).read_bytes()
    race = json.loads(data).get(str(candidate["race"]))
    if not isinstance(race, dict) or race.get("dividends_verified") is not True:
        raise ValueError("official result/dividend unavailable")
    meeting = candidate["meeting"]
    day, venue = _hkjc_meeting(meeting)
    _, actual_venue = _hkjc_meeting(f"{day}_{race.get('venue', '')}")
    if (
        race.get("racedate") != day
        or actual_venue != venue
        or str(race.get("race_no")) != str(candidate["race"])
    ):
        raise ValueError("result race identity mismatch")
    digest = _verified_hkjc_page(result_path, race, day, venue, candidate["race"])
    existing = [e for e in events if e["kind"] == "settlement" and e["key"] == key]
    if existing:
        if existing[0]["result"]["source_sha256"] == digest:
            return False
        raise ValueError("settlement already frozen; source changed")
    rows = race.get("results") or []
    actual = {str(x.get("horse_no", "")).strip(): x for x in rows}
    sealed = _runners(candidate["runners"])
    if len(actual) != len(rows) or set(actual) != set(sealed):
        raise ValueError("result runner field mismatch")
    for no, name in sealed.items():
        if stage2.normalize_horse_name(actual[no].get("horse_name")) != stage2.normalize_horse_name(name):
            raise ValueError("runner name mismatch")
    positions = {no: result_position(row.get("pos")) for no, row in actual.items()}
    finished = [position for position in positions.values() if position is not None]
    if len(finished) != len(set(finished)):
        raise ValueError("dead heat requires review")
    winners = [no for no, position in positions.items() if position == 1]
    if len(winners) != 1:
        raise ValueError("no unique official winner")
    leader = str(candidate["leader"])
    leader_status = stage2.result_status(actual[leader].get("pos"))
    if leader_status == "scratched":
        status = "void"
    elif leader_status == "finished" or classify_finish_status(None, actual[leader].get("pos")) == "started_no_finish":
        status = "final"
    else:
        raise ValueError("unknown leader status")
    if any(
        position is None and stage2.result_status(actual[no].get("pos")) != "scratched"
        and classify_finish_status(None, actual[no].get("pos")) != "started_no_finish"
        for no, position in positions.items()
    ):
        raise ValueError("unknown runner result status")
    entries = (race.get("dividends") or {}).get("WIN", [])
    matching = [x for x in entries if str(x.get("combination", "")).strip() == winners[0]]
    if len(matching) != 1:
        raise ValueError("official WIN dividend unavailable or ambiguous")
    dividend = matching[0].get("dividend_hkd_per_10")
    if (
        isinstance(dividend, bool)
        or not isinstance(dividend, (int, float))
        or not math.isfinite(dividend)
        or dividend < 10
    ):
        raise ValueError("invalid WIN dividend")
    result = {
        "result_at": datetime.now(timezone.utc).isoformat(),
        "source_sha256": digest,
        "source_path": str(Path(result_path).resolve()),
        "runners": candidate["runners"],
        "status": status,
        "winner": winners[0],
        "dividend_per_10": dividend,
    }
    return _prototype_settle(path, key, result)



def mark_public_observation(path, key):
    """Called only after the live guard, public field and manifest agree."""
    return _append(path, {"kind": "public_observation", "key": key, "source": "guard_live_v1"})


def summarize_events(events, *, observed_only=False):
    """Summarize a single consistent chain snapshot."""
    observed = {e["key"] for e in events if e.get("kind") == "public_observation"
                and e.get("source") == "guard_live_v1"}
    seals = {e["key"]: e for e in events if e["kind"] == "seal"
             and (not observed_only or e["key"] in observed)}
    settled = {e["key"]: e for e in events if e["kind"] == "settlement" and e["key"] in seals}
    valid = [e for e in settled.values() if e["result"]["status"] == "final"]
    pnl = sum(e["pnl"] for e in valid)
    return {
        "pending": len(set(seals) - set(settled)),
        "settled": len(valid),
        "hits": sum(str(e["result"].get("winner")) == str(seals[e["key"]]["candidate"]["leader"]) for e in valid),
        "void": len(settled) - len(valid),
        "pnl": pnl,
        "roi": pnl / len(valid) if valid else None,
    }


def report(path, *, observed_only=False):
    try:
        events = read_events(path)
    except FileNotFoundError:
        events = []
    return summarize_events(events, observed_only=observed_only)
