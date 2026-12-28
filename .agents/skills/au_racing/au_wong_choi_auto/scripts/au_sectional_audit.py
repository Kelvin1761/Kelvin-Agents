"""Operational AU sectional coverage, separate from the frozen forward cohort.

Uses only the requested pre-jump files from sealed manifests. A sealed score is
not proof that it reached a browser. No results, rank promotion or forward tests.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
for _folder in (HERE.parents[4], HERE.parents[2], HERE.parents[2] / "shared_racing", HERE.parents[2] / "shared_racing/scripts", HERE):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

from engine_score import engine_score, require_complete_delta  # noqa: E402
from live_record_exclusions import is_excluded  # noqa: E402
from au_lpos_common import LPOS_STATUSES, _norm, venue_key  # noqa: E402
from au_lpos_input_audit import FIELDS, input_summary  # noqa: E402,F401
from shared_wong_choi.immutable_snapshot import bounded_regular_read  # noqa: E402
from shared_wong_choi.evidence import EvidenceStore  # noqa: E402
from wongchoi_paths import DATA_ROOT, is_snapshot_staging_dir, prediction_snapshot_dir  # noqa: E402

_MEETING = re.compile(r"(\d{4}-\d\d-\d\d) (.+) Race 1-([1-9]\d*)")
_LOGIC = re.compile(r"Race_([1-9]\d*)_Logic\.json")
_SCOPE = "Race_Snapshot_Scope.json"


def _time(value):
    clock = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if clock.tzinfo is None or clock.utcoffset() is None:
        raise ValueError("missing time zone")
    return clock


def _unique(items):
    output = dict(items)
    if len(output) != len(items):
        raise ValueError("duplicate JSON key")
    return output


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique)


@dataclass(frozen=True)
class Seal:
    path: Path
    created: datetime
    completed: datetime | None
    files: dict

    def verified(self, name: str) -> bytes:
        item = self.files[name]
        raw = bounded_regular_read(self.path / name)
        if (type(item.get("bytes")) is not int or item["bytes"] != len(raw)
                or hashlib.sha256(raw).hexdigest() != item["sha256"]):
            raise ValueError("snapshot source mismatch")
        return raw


class _MissingReceipt(ValueError):
    """Only a missing ledger ID, never a disk/read/hash error."""


def _registered(meeting, path, raw, created):
    # The snapshot signature covers content, not the completion clock. The
    # prediction record independently pins the entire manifest including clocks.
    control = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (DATA_ROOT / "WongChoiControl"))
    digest = hashlib.sha256(raw).hexdigest()
    record_id = f"wc:au:prediction:{digest[:24]}"
    record = EvidenceStore(control / "evidence").load(record_id)
    body = record["body"]
    matching = [item for item in record["artifacts"]
                if Path(item["path"]).parts[-2:] == path.parts[-2:] and item["sha256"] == digest]
    if (record["record_id"] != record_id or record["domain"] != "au" or record["kind"] != "prediction"
            or body["event_id"] != meeting.name or body["snapshot_manifest_sha256"] != digest
            or _time(body["source_cutoff_at"]) != created or len(matching) != 1):
        raise ValueError("prediction receipt mismatch")


def _seal(meeting, path):
    if path.parent.is_symlink():
        raise ValueError("invalid snapshot directory")
    raw = bounded_regular_read(path)
    meta = _json(raw)
    if (meta["domain"] != "au" or meta["event_id"] != meeting.name or meta["append_only"] is not True
            or meta["schema_version"] != "wong-choi-prediction-snapshot/v1"):
        raise ValueError("snapshot identity mismatch")
    body = {"files": meta["files"], "recommendations": meta["recommendations"]}
    signature = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                          allow_nan=False).encode()).hexdigest()
    created = _time(meta["created_at"])
    seal = _time(meta["sealed_completed_at"]) if "sealed_completed_at" in meta else None
    if (signature != meta["signature"] or (seal is not None and seal < created)
            or path.parent.name != created.strftime("%Y%m%dT%H%M%S.%f%z") + "-" + signature[:12]):
        raise ValueError("snapshot identity or time mismatch")
    files = _unique([(item["name"], item) for item in meta["files"]])
    if any(not name or name in (".", "..") or Path(name).name != name for name in files):
        raise ValueError("unsafe snapshot name")
    candidate = Seal(path.parent, created, seal, files)
    try:
        _registered(meeting, path, raw, created)
    except FileNotFoundError as exc:
        # Only a coherent, single-race snapshot with an absent ledger ID
        # can be isolated. Disk failures and ledger conflicts still fail closed.
        record_id = f"wc:au:prediction:{hashlib.sha256(raw).hexdigest()[:24]}"
        if exc.args != (record_id,) or _SCOPE not in files:
            raise
        scope = _json(candidate.verified(_SCOPE))
        affected = [int(m[1]) for name in files if (m := _LOGIC.fullmatch(name))]
        if (scope["scope"] != "per_race" or type(scope["race"]) is not int
                or affected != [scope["race"]]):
            raise
        raise _MissingReceipt(scope["race"]) from exc
    return candidate


def _options(meeting, day, count, issues):
    options = defaultdict(list)
    earliest = {}
    blocked = set()
    snapshots = prediction_snapshot_dir(meeting)
    if snapshots.is_symlink():
        raise ValueError("symlinked snapshot root")
    for path in sorted(snapshots.glob("*/manifest.json")):
        if is_snapshot_staging_dir(path.parent):
            continue
        try:
            seal = _seal(meeting, path)
        except _MissingReceipt as exc:
            affected = exc.args[0]
            if affected > count:
                raise
            blocked.add(affected)
            issues["unregistered_snapshots"] += 1
            continue
        sources = [int(m[1]) for name in seal.files if (m := _LOGIC.fullmatch(name))]
        if not sources:
            continue
        scoped = _SCOPE in seal.files
        if scoped:
            scope = _json(seal.verified(_SCOPE))
            if (scope["scope"] != "per_race" or type(scope["race"]) is not int
                    or sources != [scope["race"]]):
                raise ValueError("ambiguous race scope")
        elif (seal.path / _SCOPE).exists():
            raise ValueError("unlisted race scope")
        table = _json(seal.verified("Race_Start_Times.sealed.json"))
        if not table.get("races"):
            issues["no_timetable"] += 1
            continue
        if _time(table["decision_at"]) != seal.created:
            raise ValueError("decision time mismatch")
        for no in sources:
            if not 1 <= no <= count:
                raise ValueError("race outside meeting")
            if not table["races"].get(str(no)):
                issues["no_jump"] += 1
                continue
            jump = _time(table["races"][str(no)])
            basis = table.get("tz_basis") or {}
            zone = basis.get("timezone")
            if not isinstance(zone, str) or not zone.startswith("Australia/"):
                issues["unknown_zone"] += 1
                continue
            if jump.astimezone(ZoneInfo(zone)).date().isoformat() != day:
                issues["wrong_race_day"] += 1
                continue
            earliest[no] = min(earliest.get(no, jump), jump)
            options[no].append((seal, scoped))
    if blocked:
        issues["unregistered_races"] += len(blocked)
        if len(blocked) == count:
            issues["unverified_meeting"] += 1
        for no in blocked:
            options.pop(no, None)
            earliest.pop(no, None)
    # A signed correction may legitimately precede an older timestamp. A live
    # timetable may only tighten a cutoff, never create or extend eligibility.
    current = meeting / "Race_Start_Times.json"
    if current.exists():
        current_times = _json(bounded_regular_read(current))
        if (venue_key(current_times.get("venue")) != venue_key(_MEETING.fullmatch(meeting.name).group(2))
                or not isinstance(current_times.get("races"), dict)):
            raise ValueError("wrong current timetable")
        for no, cutoff in earliest.items():
            value = current_times["races"].get(str(no))
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                issues["blank_live_jump"] += 1
                options[no].clear()
                continue
            jump = (datetime.fromtimestamp(value, ZoneInfo("UTC"))
                    if type(value) in (float, int) else _time(value))
            if jump < cutoff:
                earliest[no] = jump
                issues["shortened_cutoff"] += 1
    return options, earliest


def _rows(logic, day, venue, no):
    require_complete_delta([h.get("python_auto") or {} for h in logic["horses"].values() if not h.get("scratched")])
    race = logic["race_analysis"]
    identity = race.get("meeting_intelligence") or {}
    if (str(race["race_number"]) != str(no) or str(identity.get("date") or race.get("date"))[:10] != day
            or not venue_key(venue) or venue_key(identity.get("venue") or race.get("venue")) != venue_key(venue)):
        raise ValueError("logic identity mismatch")
    rows = {}
    names = set()
    for key, horse in logic["horses"].items():
        if horse.get("scratched"):
            continue
        auto = horse["python_auto"]
        number = str(horse.get("horse_number", key))
        name = _norm(horse["horse_name"])
        if (not name or name in names or not re.fullmatch("[1-9][0-9]*", number)
                or number != str(key)):
            raise ValueError("invalid runner identity")
        names.add(name)
        n = int(number)
        value = auto.get("lpos_avg4")
        if ((auto["lpos_status"] == "ok" and (type(value) not in (int, float) or not math.isfinite(value)))
                or (auto["lpos_status"] != "ok" and value is not None)):
            raise ValueError("invalid sectional value")
        base, final = auto["score_pre_lpos"], auto["ability_score"]
        if (n < 1 or n in rows or auto["lpos_status"] not in LPOS_STATUSES or
                any(type(v) not in (float, int) or not math.isfinite(v) for v in (base, final))):
            raise ValueError("missing or invalid score")
        rows[n] = {"n": n, "name": horse["horse_name"], "base": base, "cand": engine_score(auto),
                   "status": auto["lpos_status"], "lpos": auto.get("lpos_avg4")}
    if len(rows) < 2:
        raise ValueError("incomplete field")
    return [rows[n] for n in sorted(rows)]


def meeting_races(meeting: Path, *, cancelled=()):
    match = _MEETING.fullmatch(meeting.name)
    if not match:
        raise ValueError("wrong meeting")
    day, venue, total = match.groups()
    count = int(total)
    issues = Counter()
    options, earliest = _options(meeting, day, count, issues)
    races = []
    for no in range(1, count + 1):
        if no in cancelled:
            continue
        pool = [(seal, scoped) for seal, scoped in options[no] if (seal.completed or seal.created) < earliest[no]]
        if not pool:
            issues["no_pre_start" if options[no] else "no_usable_seal"] += 1
            continue
        completed = [(s, scoped) for s, scoped in pool if s.completed is not None]
        choices = completed or pool
        stamp = max(s.completed or s.created for s, _ in choices)
        latest = [(s, scoped) for s, scoped in choices if (s.completed or s.created) == stamp]
        if len(latest) != 1:
            issues["ambiguous_latest"] += 1
            continue
        seal, scoped = latest[0]
        try:
            logic = _json(seal.verified(f"Race_{no}_Logic.json"))
            rows = _rows(logic, day, venue, no)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            issues["invalid_logic"] += 1
            continue
        races.append({"date": day, "meeting": meeting.name, "venue": venue, "race": no,
                      "distance": logic["race_analysis"].get("distance"), "seal": seal,
                      "scoped": scoped, "jump": earliest[no], "rows": rows})
    return races, issues


def collect(root: Path, day: str, *, expected_venues=(), inventory=None, after_day=None):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("invalid day")
    if after_day is not None:
        if after_day.utcoffset() is None or after_day.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() <= day:
            raise ValueError("not a closed day")
        shared = str(HERE.parents[2] / "shared_racing/scripts")
        if shared not in sys.path:
            sys.path.insert(0, shared)
        from au_timetable_evidence import confirmed_abandoned
    found = defaultdict(list)
    for folder in (root, root / "Archive"):
        for meeting in folder.glob(f"{day} * Race 1-*"):
            if meeting.is_dir() and _MEETING.fullmatch(meeting.name):
                found[meeting.name].append(meeting)
    info = Counter(meetings=len(found))
    excluded = {name for name in found if is_excluded("au", name)}
    venues = Counter(venue_key(_MEETING.fullmatch(k).group(2)) for k in found if k not in excluded)
    missing_venues = {venue_key(v) for v in expected_venues} - set(venues)
    if missing_venues:
        info["missing_meetings"] = len(missing_venues)
    races = []
    for name, paths in sorted(found.items()):
        if name in excluded:
            info["excluded"] += 1
            continue
        _, venue, count = _MEETING.fullmatch(name).groups()
        if len(count) > 2:
            raise ValueError("invalid race count")
        ambiguous = len(paths) != 1 or paths[0].is_symlink() or venues[venue_key(venue)] != 1
        cancelled = set()
        if not ambiguous and after_day is not None:
            try:
                confirmed = confirmed_abandoned(paths[0], after_day)
                if not isinstance(confirmed, set) or any(
                        type(i) is not int or not 1 <= i <= int(count) for i in confirmed):
                    raise ValueError("invalid cancellation list")
                cancelled = confirmed
            except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
                info["unverified_cancellation"] += 1
        if cancelled:
            info["cancelled"] += len(cancelled)
        info["expected"] += int(count) - len(cancelled)
        # Ambiguous venue identities stay in expected and are reported separately.
        # Do not let a duplicate identity invalidate all other venue evidence.
        if inventory is not None and not ambiguous:
            inventory.extend((day, venue, n) for n in range(1, int(count) + 1) if n not in cancelled)
        if ambiguous:
            info["duplicate_or_linked_meeting"] += 1
            continue
        try:
            selected, gaps = meeting_races(paths[0], cancelled=cancelled)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError):
            info["unverified_meeting"] += 1
            continue
        info.update(gaps)
        races.extend(selected)
    return races, dict(info)


def coverage(races):
    counts = Counter()
    for race in races:
        rows = race["rows"]
        counts["races"] += 1
        counts["scoped"] += int(race["scoped"])
        counts["races_with_signal"] += any(r["status"] == "ok" for r in rows)
        missing = sum(r["status"] == "no_prerace_page" for r in rows)
        counts["unavailable_races"] += missing == len(rows)
        if 0 < missing < len(rows):
            counts["partial_races"] += 1
            counts["partial_missing_horses"] += missing
        counts["horses"] += len(rows)
        counts.update(r["status"] for r in rows)
        counts["missing_moved"] += sum(r["status"] != "ok" and r["base"] != r["cand"] for r in rows)
        before = [r["n"] for r in sorted(rows, key=lambda r: -r["base"])]
        after = [r["n"] for r in sorted(rows, key=lambda r: -r["cand"])]
        counts["rank_changed"] += before != after
        counts["leader_changed"] += before[0] != after[0]
    return dict(counts)


def source_problems(segments, sealed_count):
    """One primary reason per sealed race, excluding legacy/unstarted inventory gaps."""
    if type(sealed_count) is not int or sealed_count < 0:
        raise ValueError("invalid sealed count")
    if not sealed_count:
        return {}
    if not isinstance(segments, dict) or segments.get("unavailable"):
        return {"unchecked": sealed_count}
    reasons = ("race_missing_page", "race_unknown", "race_after_jump",
               "race_after_seal_start", "race_roster_unverified")
    verified = segments.get("verified_races")
    if type(verified) is not int or not 0 <= verified <= sealed_count:
        return {"unchecked": sealed_count}
    values = {key: segments.get(key, 0) for key in reasons}
    if any(type(value) is not int or value < 0 for value in values.values()):
        return {"unchecked": sealed_count}
    left = sealed_count - verified - sum(values.values())
    if left < 0:
        return {"unchecked": sealed_count}
    if left:
        values["unchecked"] = left
    return {key: value for key, value in values.items() if value}


def source_summary(problems):
    parts = {"race_missing_page": "欠可核實分段頁", "race_unknown": "場次或時間未能核實",
             "race_after_jump": "開跑後先收到", "race_after_seal_start": "評分封存時未收到",
             "race_roster_unverified": "馬匹名單待核對", "unchecked": "未完成分段來源核對"}
    return "，".join(f"{n} 場{parts[key]}" for key,n in problems.items())


def partial_summary(stats):
    horses = stats.get("partial_missing_horses", 0)
    if not horses:
        return ""
    return f"{stats['partial_races']} 場有部分馬匹欠分段頁，共 {horses} 匹"


def current_sources(root, day, now):
    """Read only registered, completed race seals and pre-existing mobile pages."""
    from au_lpos_timing_audit import segment_coverage
    from au_mobile_sectionals import load_prerace

    if now.utcoffset() is None or now.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() != day:
        raise ValueError("not current Sydney date")
    races, info = collect(root, day)
    unverified = any(info.get(k) for k in ("unverified_meeting", "duplicate_or_linked_meeting",
                                           "unverified_cancellation"))
    selected = [r for r in races if r["seal"].completed is not None and r["seal"].completed < now]
    if not selected:
        return {"sealed": 0, "expected": info.get("expected", 0), "problems": {}, "unused": 0, "mismatch": 0,
                "partial_races": 0, "partial_missing_horses": 0, "input_error": 0, "invalid_cells": 0,
                **dict.fromkeys(FIELDS, 0),
                "unverified": unverified}
    expected = [(r["date"], r["venue"], r["race"]) for r in selected]
    pages = load_prerace(day, before=now, root=root)
    segments = segment_coverage(selected, pages, expected=expected)
    used = coverage(selected)
    return {"sealed": len(selected), "expected": info.get("expected", 0),
            "partial_races": used.get("partial_races", 0),
            "partial_missing_horses": used.get("partial_missing_horses", 0),
            "input_error": used.get("input_error", 0),
            "invalid_cells": segments.get("cell_invalid", 0),
            **{key: segments.get(key, 0) for key in FIELDS},
            "unused": used.get("unavailable_races", 0), "mismatch": used.get("identity_mismatch", 0),
            "unverified": unverified,
            "problems": source_problems(segments, len(selected))}


def audit_day(root: Path, day: str, *, expected_venues=(), after_day=None):
    inventory = []
    races, info = collect(root, day, expected_venues=expected_venues, inventory=inventory, after_day=after_day)
    verified = [r for r in races if r["seal"].completed]
    segments = {}
    if inventory:
        try:
            from au_lpos_timing_audit import segment_coverage
            from au_mobile_sectionals import load_prerace
            # The AU day can include a WA race after midnight Sydney time.
            # Use the latest local midnight, capped by the actual inspection.
            end = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Australia/Perth")) + timedelta(days=1)
            if after_day is not None:
                end = min(end, after_day)
            pages = load_prerace(day, before=end, root=root)
            segments = segment_coverage(verified, pages, expected=inventory)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError):
            # A broken diagnostic must not discard the original sealed score audit.
            segments = {"unavailable": 1, "expected_races": len(inventory)}
    return {"date": day, **info, "segments": segments,
            "verified": coverage(verified),
            "creation_only": coverage([r for r in races if not r["seal"].completed])}
