"""Read-only, count-only audit of the AU outputs after yesterday's races.

The scheduler can finish successfully despite a missing post-review or some
unsettleable place records. Do not settle, grade, replay evidence or write here.
"""
from collections import Counter
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

_ZONE = ZoneInfo("Australia/Sydney")
_PLACES = ("sb_place_early", "bf_place_t10")
_ARMS = _PLACES + ("sb_early", "bf_t10")
_READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError)


def _observation(code, name, state, day, detail, **counts):
    return {"domain": "au", "source": name, "status": state, "error": f"{day} {detail}",
            "runtime": {"code": code, "date": day, **counts}}


def _require(ok):
    if not ok:
        raise ValueError("inconsistent AU outputs")


def _count(value):
    _require(type(value) is int and value >= 0)
    return value


def _review(control, day, expected, now):
    stem = Path(control) / "reviews" / "au" / day
    report, page = stem.with_suffix(".json"), stem.with_suffix(".md")
    for path in (report, page):
        _require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 64 * 1024**2)
    heading, _, body = page.read_text(encoding="utf-8").partition("\n")
    _require(heading == f"# AU 自動覆盤 {day}" and body.strip())
    record = json.loads(report.read_bytes())
    generated = datetime.fromisoformat(record["generated_at"].replace("Z", "+00:00"))
    _require(generated.tzinfo is not None and generated.timestamp() <= now
             and generated.astimezone(_ZONE).date().isoformat() >= day)
    _require(record["platform"] == "au" and record["date"] == day)
    recon = record["reconciliation"]
    _require(recon["ok"] is True and _count(recon["missing_races"]) == 0
             and _count(recon["unjoined_horses"]) == 0 and not (record.get("pair_autopsy") or {}).get("error"))
    races = _count(record["summary"]["races"])
    meetings = set()
    total = 0
    for row in recon["meetings"]:
        name = row["meeting"]
        _require(re.fullmatch(re.escape(day) + r" .+ Race 1-[1-9]\d*", name) and name not in meetings)
        meetings.add(name)
        n = _count(row["results_races"])
        _require(n == _count(row["detail_races"]) == _count(row["prob_races"]) and n > 0
                 and n == int(name.rsplit("-", 1)[1]))
        total += n
    _require(total == races == expected)
    return meetings


def _rows(root, suffix, day):
    path = Path(root) / f"AU_Benter_Stage2{suffix}.jsonl"
    _require(path.is_file() and not path.is_symlink())
    with path.open("rb") as stream:
        while line := stream.readline(2 * 1024**2 + 1):
            _require(len(line) <= 2 * 1024**2 and line.endswith(b"\n"))
            item = json.loads(line)
            if date.fromisoformat(item["day"]).isoformat() == day:
                yield item


def benter_race_key(item, day):
    name = item["meeting"]
    match = re.fullmatch(re.escape(day) + r" .+ Race 1-([1-9]\d*)", name)
    _require(match and 1 <= _count(item["race"]) <= int(match[1]))
    return name, item["race"]


def _benter(root, day, expected, meetings):
    last = None
    for last in _rows(root, "_Status", day):
        pass
    _require(last and last["status"] == "ok")
    predictions, outcomes = {}, {}
    counts = Counter()
    for item in _rows(root, "", day):
        arm = item["arm"]
        key = (*benter_race_key(item, day), arm)
        _require(arm in _ARMS and key not in predictions)
        counts[arm] += 1
        if arm in _PLACES:
            k = _count(item["k"])
            names = item["field"]
            _require(k in (2, 3) and len(names) >= k and all(isinstance(n, str) and n.strip() for n in names.values())
                     and len(set(names.values())) == len(names))
            predictions[key] = k, set(names.values())
        else:
            predictions[key] = None
    for arm in _ARMS:
        info = last["arms"][arm]
        written, skipped = _count(info["written"]), _count(info["skipped"])
        reasons = info["skip_reasons"]
        _require(written + skipped == _count(info["candidates"])
                 and sum(map(_count, reasons.values())) == skipped
                 and counts[arm] == written + _count(reasons.get("already_sealed", 0)))
    for item in _rows(root, "_Results", day):
        arm = item.get("arm")
        key = (*benter_race_key(item, day), arm)
        _require(key not in outcomes)
        state = item["status"]
        if arm is None:
            _require(state in ("matched", "unmatched"))
        else:
            _require(arm in _PLACES and key in predictions and state in ("matched", "void", "settle_error"))
            k, names = predictions[key]
            _require(_count(item["k"]) == k)
            if state == "matched":
                placed = item["placed"]
                _require(isinstance(placed, list) and len(placed) >= k and len(set(placed)) == len(placed)
                         and set(placed) <= names)
        outcomes[key] = state
    base = {(name, race) for (name, race, arm), status in outcomes.items() if arm is None and status == "matched"}
    if meetings is not None:
        _require(all(key[0] in meetings for block in (predictions, outcomes) for key in block))
    _require(sum(key[2] is None for key in outcomes) <= expected)
    place_rows = [outcomes.get(key) for key in predictions if key[2] in _PLACES]
    matched, void = place_rows.count("matched"), place_rows.count("void")
    missing_place = place_rows.count(None)
    settle_errors = place_rows.count("settle_error")
    pending = missing_place + settle_errors
    _require(matched + void + pending == len(place_rows))
    # Multiple arms may share a race. Count an unmatched base race only once.
    missing = len({k[:2] for k in predictions} - base)
    return dict(samples=len(place_rows), matched=matched, void=void, pending=pending,
                missing_place=missing_place, settle_errors=settle_errors,
                unpaired=max(expected - len(base), missing), expected=expected)


def check(root, control, now, result):
    """Use the same race denominator and exclusions as the finish-sheet audit."""
    local = datetime.fromtimestamp(now, _ZONE)
    day = (local.date() - timedelta(days=1)).isoformat()
    audit = result.get("runtime") or {}
    expected = audit.get("samples")
    if audit.get("date") != day or type(expected) is not int or expected < 1:
        return []  # No positive fixture count. The parent reports unreadable or ambiguous cards.
    if local.time() < time(7, 45):
        return []  # Night run still has time. Check at the first existing daily sweep.
    rows, meetings = [], None
    try:
        meetings = _review(control, day, expected, now)
        rows.append(_observation("au_review", "賽後覆盤核數", "ok", day,
                                 f"{expected} 場核數相符", samples=expected))
    except _READ_ERRORS:
        rows.append(_observation("au_review", "賽後覆盤核數", "error", day,
                                 f"應有 {expected} 場，缺報告或核數不符", samples=expected))
    try:
        stats = _benter(root, day, expected, meetings)
        pending = stats["pending"]
        unpaired = stats["unpaired"]
        state = "warn" if pending or unpaired or not stats["samples"] else "ok"
        note = (f"入位紀錄 {stats['samples']} 筆，已配對 {stats['matched']}，作廢 {stats['void']}，"
                f"待查 {pending}（未有結算紀錄 {stats['missing_place']}，結算核對失敗 {stats['settle_errors']}）。"
                f"基準未配對 {unpaired} 場")
        if not stats["samples"]:
            note += "，未有可核對入位紀錄"
        rows.append(_observation("au_benter", "Benter 賽後核對", state, day, note, **stats))
    except _READ_ERRORS:
        rows.append(_observation("au_benter_error", "Benter 賽後核對", "error", day,
                                 "未完成、紀錄缺失或數目不符", expected=expected))
    return rows
