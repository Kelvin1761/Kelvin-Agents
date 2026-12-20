"""Read-only, count-only audit of the AU outputs after yesterday's races.

The scheduler can finish successfully despite a missing post-review or some
unsettleable place records. Do not settle, grade, replay evidence or write here.
"""
from collections import Counter
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

_SHARED = Path(__file__).resolve().parents[1] / "skills/shared_racing/scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))
from au_timetable_evidence import confirmed_abandoned, meeting_id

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


def _review(root, control, day, expected, now):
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
    meetings = {}
    total = 0
    for row in recon["meetings"]:
        name = row["meeting"]
        identity = meeting_id(name)
        _require(identity and identity[0] == day and name not in meetings)
        folders = [base / name for base in (Path(root), Path(root) / "Archive")
                   if (base / name).exists() or (base / name).is_symlink()]
        _require(len(folders) <= 1 and all(not f.is_symlink() and f.is_dir() for f in folders))
        cancelled = confirmed_abandoned(folders[0], datetime.fromtimestamp(now, _ZONE)) if folders else set()
        meetings[name] = cancelled
        n = _count(row["results_races"])
        _require(n == _count(row["detail_races"]) == _count(row["prob_races"]) and n > 0
                 and n + len(cancelled) == identity[2])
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
    _require(isinstance(item, dict))
    name = item.get("meeting")
    identity = meeting_id(name)
    _require(identity and identity[0] == day and 1 <= _count(item.get("race")) <= identity[2])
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
    surplus = 0
    for arm in _ARMS:
        info = last["arms"][arm]
        written, skipped = _count(info["written"]), _count(info["skipped"])
        reasons = info["skip_reasons"]
        accounted = written + _count(reasons.get("already_sealed", 0))
        _require(written + skipped == _count(info["candidates"])
                 and sum(map(_count, reasons.values())) == skipped
                 and counts[arm] >= accounted)
        # A rerun can skip before deduplication. Aggregate receipts cannot
        # authenticate earlier keys; keep a visible warning, never infer success.
        surplus += counts[arm] - accounted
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
    cancelled = set()
    if meetings is not None:
        _require(all(key[0] in meetings for block in (predictions, outcomes) for key in block))
        cancelled = {(name, race) for name, races in meetings.items() for race in races}
        for key, state in outcomes.items():
            if key[:2] in cancelled:
                # The base feed has no void schema. Only an unmatched row
                # or an explicit place void can coexist with a cancellation.
                _require(state == ("unmatched" if key[2] is None else "void"))
    _require(sum(key[2] is None and key[:2] not in cancelled for key in outcomes) <= expected)
    place_rows = [outcomes.get(key) for key in predictions if key[2] in _PLACES]
    matched, void = place_rows.count("matched"), place_rows.count("void")
    missing_place = place_rows.count(None)
    settle_errors = place_rows.count("settle_error")
    pending = missing_place + settle_errors
    _require(matched + void + pending == len(place_rows))
    # Multiple arms may share a race. Count an unmatched base race only once.
    missing = len({k[:2] for k in predictions} - base - cancelled)
    return dict(samples=len(place_rows), matched=matched, void=void, pending=pending,
                surplus_unverified=surplus, cancelled=len(cancelled),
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
        meetings = _review(root, control, day, expected, now)
        rows.append(_observation("au_review", "賽後覆盤核數", "ok", day,
                                 f"{expected} 場核數相符", samples=expected))
    except _READ_ERRORS:
        rows.append(_observation("au_review", "賽後覆盤核數", "error", day,
                                 f"應有 {expected} 場，缺報告或核數不符", samples=expected))
    try:
        stats = _benter(root, day, expected, meetings)
        pending = stats["pending"]
        unpaired = stats["unpaired"]
        state = "warn" if pending or unpaired or stats["surplus_unverified"] or not stats["samples"] else "ok"
        note = (f"入位紀錄 {stats['samples']} 筆，已配對 {stats['matched']}，作廢 {stats['void']}，"
                f"待查 {pending}（未有結算紀錄 {stats['missing_place']}，結算核對失敗 {stats['settle_errors']}）。"
                f"基準未配對 {unpaired} 場")
        if stats["surplus_unverified"]:
            note += f"，另有 {stats['surplus_unverified']} 筆封存未能用本輪紀錄核實來源"
        if stats["cancelled"]:
            note += f"，取消 {stats['cancelled']} 場（保留原有待查紀錄）"
        if not stats["samples"]:
            note += "，未有可核對入位紀錄"
        rows.append(_observation("au_benter", "Benter 賽後核對", state, day, note, **stats))
    except _READ_ERRORS:
        rows.append(_observation("au_benter_error", "Benter 賽後核對", "error", day,
                                 "未完成、紀錄缺失或數目不符", expected=expected))
    return rows
