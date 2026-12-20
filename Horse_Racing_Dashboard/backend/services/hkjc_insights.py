"""HKJC 即場形勢: race-day jockey / trainer / partnership standings and track bias.

Display only: nothing here feeds scoring or selection. Every number is a count
of finishing places on ONE race day, taken from the official results database
(`HKJC_Race_Results_Database/hkjc results YYYY YY/<date>/full_day_results.json`);
no odds, no returns, no season aggregates (Kelvin 2026-11-04: "everything is
just for that day's race only"). Only the newest meeting is shown: once its
pre-race analysis is done it replaces the last one, every name on the card at
zero until its results land.
"""
from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

VENUES = {"沙田": "ST", "ShaTin": "ST", "跑馬地": "HV", "HappyValley": "HV"}
DRAW_BUCKETS = (("inner", 1, 4), ("middle", 5, 9), ("outer", 10, 99))  # 同檔位×跑法、戰場全景一個標準（Kelvin 2026-11-16／17）
STYLES = ("front", "middle", "back")
MEETINGS_KEPT = 1  # only the newest meeting (Kelvin 2026-11-04: no need to show previous race days)
HK = timezone(timedelta(hours=8))


def _int(value):
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def _race_conditions(race: dict) -> dict:
    """Distance, class, going and rail live in the sectional-times header rows."""
    text = " ".join(str(cell) for row in race.get("sectional_times") or [] for cell in row)
    distance = _int(race.get("distance")) or _int((re.search(r"(\d{3,4})米", text) or [None, None])[1])
    going = race.get("going") or (re.search(r"場地狀況\s*:\s*(\S+)", text) or [None, None])[1]
    course = race.get("course") or race.get("track") or (re.search(r"賽道\s*:\s*([^：]+?賽道|全天候跑道)", text) or [None, None])[1] or ""
    rail = "AWT" if "全天候" in course else (re.search(r'"([A-C](?:\+\d)?)"', course) or [None, None])[1]
    klass = race.get("class_info") or (re.search(r"(第[一二三四五]班|一級賽|二級賽|三級賽|新馬賽|國際一級賽)", text) or [None, None])[1]
    return {"distance": distance, "going": going, "rail": rail, "class": klass}


def _result_files(results_root: Path):
    """Canonical full-day files, then tonight's per-race live captures (`_live/<date>.json`).

    The live file is written race by race by hkjc_live_results.py; a race already in
    the canonical file is always taken from there.
    """
    root = Path(results_root)
    for path in sorted(root.glob("hkjc results */*/full_day_results.json")):
        yield path.parent.name[:10], path
    for path in sorted((root / "_live").glob("????-??-??.json")):
        yield path.stem, path


def load_runners(results_root: Path) -> list[dict]:
    """Actual starters for full results, known places only for a provisional race."""
    import sys
    root = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing"
    for scripts in (root / "hkjc_daily_auto", root / "hkjc_wong_choi_auto/scripts"):
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
    from hkjc_result_position import result_position
    from hkjc_racing_engine.career import classify_finish_status
    from hkjc_racing_engine.starts import is_valid_start
    chosen, conflicts = {}, set()
    for day, path in _result_files(results_root):
        try:
            date.fromisoformat(day)
            meeting = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        canonical = path.name == "full_day_results.json"
        for raw_key, race in meeting.items() if isinstance(meeting, dict) else []:
            if not isinstance(race, dict) or str(race.get("racedate") or day)[:10] != day:
                continue
            number = _int(race.get("race_no"))
            venue = VENUES.get(str(race.get("venue") or ""))
            provisional = race.get("provisional", False)
            if not number or not venue or not isinstance(provisional, bool):
                continue
            if str(raw_key).isdecimal() and int(raw_key) != number:
                continue
            results = race.get("results")
            if not isinstance(results, list) or not all(isinstance(r, dict) for r in results):
                continue
            starters = [r for r in results if is_valid_start(r.get("pos"))
                        and classify_finish_status(result_position(r.get("pos")), r.get("pos"))
                        in ("finished", "started_no_finish")]
            if provisional:
                # Old captures padded the places with every unconfirmed card entry.
                starters = [r for r in starters if result_position(r.get("pos")) in (1, 2, 3, 4)]
            if not any(result_position(r.get("pos")) == 1 for r in starters):
                continue
            key = (day, number)
            priority = (not provisional, canonical)
            if key in chosen and priority < chosen[key][0]:
                continue
            rows = []
            conditions = _race_conditions(race)
            for row in starters:
                pos = result_position(row.get("pos"))
                positions = str(row.get("running_positions") or "").split()
                rows.append({
                    "day": day, "venue": venue, "race": number,
                    "provisional": provisional, "field": len(starters) if not provisional else None,
                    **conditions, "jockey": str(row.get("jockey") or "").strip(),
                    "trainer": str(row.get("trainer") or "").strip(), "draw": _int(row.get("draw")),
                    "pos": pos, "early": _int(positions[0]) if not provisional and positions else None,
                    "horse": str(row.get("horse_name") or "").strip(),
                })
            if key in chosen and priority == chosen[key][0]:
                if chosen[key][1] != rows:
                    conflicts.add(key)
                continue
            conflicts.discard(key)
            chosen[key] = priority, rows
    return [row for key, (_, rows) in chosen.items() if key not in conflicts for row in rows]


def load_card(racing_root: Path, *, keep: int = MEETINGS_KEPT) -> list[dict]:
    """Jockey / trainer per declared runner of each meeting the pre-race analysis has finished.

    `HKJC_Auto_Scoring.csv` is written once the auto engine has scored the card, so its
    presence is the "analysis is made" marker: from then on the meeting shows in
    即場形勢 with every name at zero until results land (Kelvin 2026-11-04).
    """
    card, analysed = [], 0
    for folder in sorted((p for p in Path(racing_root).glob("????-??-??_*") if p.is_dir()), reverse=True):
        day, _, venue_name = folder.name.partition("_")
        venue = VENUES.get(venue_name)
        path = folder / "HKJC_Auto_Scoring.csv"
        if not venue or not path.is_file():
            continue  # facts extracted but not analysed yet: the previous meeting stays
        if analysed == keep:
            break
        analysed += 1
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except (OSError, csv.Error):
            continue
        for row in rows:
            race = _int(row.get("race_number"))
            if race:
                card.append({"day": day, "venue": venue, "race": race,
                             "jockey": str(row.get("jockey") or "").strip(),
                             "trainer": str(row.get("trainer") or "").strip()})
    return card


def draw_bucket(draw):
    return next((name for name, low, high in DRAW_BUCKETS if draw and low <= draw <= high), None)


def run_style(early, field):
    """單仗跑法：同 Wong Choi 唯一標準（hkjc_racing_engine/run_style.py）—— 第一個沿途位 ÷ 完成匹數，
    ≤ 0.30 放頭、≤ 0.60 守中、其餘後上。"""
    label = _engine_run_style().classify(_engine_run_style().fraction(early, field))
    return {"放頭": "front", "守中": "middle", "後上": "back"}.get(label)


def _engine_run_style():
    import importlib
    import sys
    scripts = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return importlib.import_module("hkjc_racing_engine.run_style")


def _tally(rows):
    places = [r["pos"] for r in rows]
    starts = len(rows)
    counts = [sum(1 for p in places if p == n) for n in (1, 2, 3, 4)]
    return {"starts": starts, "w": counts, "top3": sum(counts[:3]), "top4": sum(counts)}


def _standings(rows, key, card=()):
    """Placings from results; names still to ride tonight (from the card) are listed at zero."""
    groups, rides = defaultdict(list), defaultdict(int)
    for row in rows:
        name = key(row)
        if name and all(name):
            groups[name].append(row)
    for row in card:
        name = key(row)
        if name and all(name):
            rides[name] += 1
    table = []
    for name in {**groups, **rides}:
        table.append({"name": list(name) if isinstance(name, tuple) else name, **_tally(groups.get(name, [])),
                      "rides": len(groups.get(name, [])) + rides.get(name, 0)})
    # 馬會排法：冠、亞、季、殿次數，再按出賽少者先；未有賽果嘅按今晚坐騎多者先。
    table.sort(key=lambda t: (*(-n for n in t["w"]), t["starts"], -t["rides"]))
    # The UI folds long lists. Its “顯示全部” must cover the same starts as the other two tables.
    return table


def _bias(rows):
    """Where tonight's placings came from: draw bucket and run style, counted not rated."""
    return {
        "draw": {b: _tally([r for r in rows if draw_bucket(r["draw"]) == b]) for b, _, _ in DRAW_BUCKETS},
        "style": {s: _tally([r for r in rows if run_style(r["early"], r["field"]) == s]) for s in STYLES},
    }


def surface(rail) -> str:
    """草地／全天候：場地偏差一定要分開計（Kelvin 2026-11-27：沙田草泥混合日撈埋計會互相污染）。"""
    return "awt" if rail == "AWT" else "turf"


def _bias_by_surface(rows):
    """Same tallies as `_bias`, one table per surface that has results, with its race count."""
    out = {}
    for key in ("turf", "awt"):
        part = [r for r in rows if surface(r["rail"]) == key]
        if part:
            out[key] = {**_bias(part), "races": len({r["race"] for r in part})}
    return out


def _meeting_races(rows):
    """Race-by-race winners of one meeting: what the live panel shows as results land."""
    races = defaultdict(list)
    for row in rows:
        races[row["race"]].append(row)
    out = []
    for number in sorted(races):
        field = races[number]
        placed = sorted((r for r in field if r["pos"] and r["pos"] <= 4), key=lambda r: r["pos"])
        first = field[0]
        out.append({
            "race": number, "distance": first["distance"], "rail": first["rail"], "going": first["going"],
            "class": first["class"], "field": first["field"], "provisional": first["provisional"],
            "placed": [{"pos": r["pos"], "horse": r["horse"], "jockey": r["jockey"], "trainer": r["trainer"],
                        "draw": r["draw"], "bucket": draw_bucket(r["draw"]), "style": None if r["provisional"] else run_style(r["early"], r["field"])}
                       for r in placed],
        })
    return out


def build_insights(results_root: Path, *, card_root: Path | None = None, today: date | None = None,
                   keep: int = MEETINGS_KEPT) -> dict:
    runners = load_runners(results_root)
    card = load_card(card_root, keep=keep) if card_root else []
    if not runners and not card:
        return {"status": "unavailable", "generated_at": datetime.now(timezone.utc).isoformat()}
    today = today or datetime.now(HK).date()
    days = sorted({r["day"] for r in runners + card}, reverse=True)[:keep]
    meetings = []
    for day in days:
        rows = [r for r in runners if r["day"] == day]
        declared = [r for r in card if r["day"] == day]
        # One HK venue per day. Disagreeing or provisional results cannot enter statistics.
        venues = {r["venue"] for r in (declared or rows)}
        if len(venues) != 1:
            continue
        rows = [r for r in rows if r["venue"] in venues]
        done = {r["race"] for r in rows}
        confirmed = [r for r in rows if not r["provisional"]]
        upcoming = [r for r in declared if r["race"] not in done]
        meetings.append({
            "day": day, "venue": (rows or declared)[0]["venue"],
            "scheduled": len({r["race"] for r in rows + declared}),
            "races": _meeting_races(rows),
            "jockeys": _standings(confirmed, lambda r: r["jockey"], upcoming),
            "trainers": _standings(confirmed, lambda r: r["trainer"], upcoming),
            "combos": _standings(confirmed, lambda r: (r["jockey"], r["trainer"]), upcoming),
            "bias": _bias(confirmed),  # 全日（舊介面保留）；分場地睇 bias_by_surface
            "bias_by_surface": _bias_by_surface(confirmed),
        })
    if not meetings:
        return {"status": "unavailable", "generated_at": datetime.now(timezone.utc).isoformat()}
    return {
        "status": "valid", "results_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "latest_is_today": meetings[0]["day"] == today.isoformat(),
        "meetings": meetings,
    }


def _count(n):
    return type(n) is int and n >= 0


def _valid_tally(row):
    if not isinstance(row, dict) or not _count(row.get("starts")):
        return False
    w = row.get("w")
    return (isinstance(w, list) and len(w) == 4 and all(map(_count, w))
            and sum(w) <= row["starts"] and _count(row.get("top3")) and _count(row.get("top4"))
            and row["top3"] == sum(w[:3]) and row["top4"] == sum(w))


def _valid_bias(bias):
    return (isinstance(bias, dict)
            and all(isinstance(bias.get(group), dict) and all(_valid_tally(bias[group].get(k)) for k in keys)
                    for group, keys in (("draw", [b for b, _, _ in DRAW_BUCKETS]), ("style", STYLES))))


def _valid_result(row):
    if (not isinstance(row, dict) or not _count(row.get("race")) or not 1 <= row["race"] <= 99
            or not isinstance(row.get("provisional"), bool) or not isinstance(row.get("placed"), list)
            or row.get("distance") is not None and not _count(row["distance"])
            or row.get("rail") is not None and not isinstance(row["rail"], str)):
        return False
    for place in row["placed"]:
        if (not isinstance(place, dict) or not _count(place.get("pos")) or not 1 <= place["pos"] <= 4
                or not all(isinstance(place.get(k), str) for k in ("horse", "jockey", "trainer"))
                or place.get("draw") is not None and not _count(place["draw"])
                or place.get("bucket") not in (None, *(b for b, _, _ in DRAW_BUCKETS))
                or place.get("style") not in (None, *STYLES)):
            return False
    return any(p["pos"] == 1 for p in row["placed"])


def _valid_meeting(meeting):
    if not isinstance(meeting, dict):
        return False
    try:
        if date.fromisoformat(meeting.get("day")).isoformat() != meeting["day"]:
            return False
    except (TypeError, ValueError):
        return False
    races, split = meeting.get("races"), meeting.get("bias_by_surface")
    if (meeting.get("venue") not in ("ST", "HV")
            or not _count(meeting.get("scheduled")) or not 1 <= meeting["scheduled"] <= 99
            or not isinstance(races, list) or not all(map(_valid_result, races))
            or len({r["race"] for r in races}) != len(races) or len(races) > meeting["scheduled"]
            or not _valid_bias(meeting.get("bias")) or not isinstance(split, dict)):
        return False
    for key, table in split.items():
        if key not in ("turf", "awt") or not _valid_bias(table) or not _count(table.get("races")):
            return False
    for kind in ("jockeys", "trainers", "combos"):
        if not isinstance(meeting.get(kind), list):
            return False
        for row in meeting[kind]:
            if not _valid_tally(row) or not _count(row.get("rides")) or row["rides"] < row["starts"]:
                return False
            name = row.get("name")
            if kind == "combos":
                if not isinstance(name, list) or len(name) != 2 or not all(isinstance(n, str) for n in name):
                    return False
            elif not isinstance(name, str):
                return False
    return True


def select_insights(fresh, cached):
    """A partial refresh cannot silently drop a confirmed race, provisional race or card."""
    def usable(doc):
        return (isinstance(doc, dict) and doc.get("status") == "valid" and doc.get("results_version") == 2
                and isinstance(doc.get("meetings"), list) and doc["meetings"]
                and all(map(_valid_meeting, doc["meetings"]))
                and isinstance(doc.get("missing_races", []), list)
                and all(_count(n) and 1 <= n <= 99 for n in doc.get("missing_races", [])))

    def numbers(meeting, official=False):
        return {row["race"] for row in meeting["races"] if not official or not row["provisional"]}

    if not usable(cached):
        return fresh if usable(fresh) else {"status": "unavailable"}
    if usable(fresh):
        current, previous = fresh["meetings"][0], cached["meetings"][0]
        if current["day"] > previous["day"]:
            return fresh
        if (current["day"] == previous["day"] and current["venue"] == previous["venue"]
                and numbers(previous, True) <= numbers(current, True)):
            missing = (numbers(previous) | set(cached.get("missing_races", []))) - numbers(current)
            if not missing and previous["scheduled"] <= current["scheduled"]:
                return fresh
            # Keep later official results even during a partial card refresh.
            if numbers(previous, True) < numbers(current, True) or cached.get("incomplete"):
                first = {**current, "scheduled": max(previous["scheduled"], current["scheduled"])}
                return {**fresh, "incomplete": True, "latest_is_today": False, "missing_races": sorted(missing),
                        "meetings": [first, *fresh["meetings"][1:]]}
    return {**cached, "stale": True, "latest_is_today": False}


def export_insights(repo_root: Path) -> dict:
    """Locate the canonical results database the reflector writes."""
    import sys
    sys.path.insert(0, str(Path(repo_root)))
    try:
        from wongchoi_paths import HK_RACING
    finally:
        sys.path.remove(str(Path(repo_root)))
    return build_insights(Path(HK_RACING) / "HKJC_Race_Results_Database", card_root=Path(HK_RACING))
