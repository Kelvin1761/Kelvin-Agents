"""One definition of the live HK windows for dispatch and coverage checks."""
from __future__ import annotations

from datetime import datetime, timedelta

WINDOWS = (("t30", 28 * 60, 32 * 60), ("t10", 8 * 60, 12 * 60),
           ("t5", 240, 360), ("t2", 90, 150), ("t1", 20, 80))


def next_short_delay(starts, now):
    """Only bridge the small gap where a late one-minute tick can skip a whole window."""
    delays = []
    for start in starts:
        remaining = (start - now).total_seconds()
        for name, lower, upper in WINDOWS:
            if name in ("t1", "t2") and 0 < remaining - upper <= 20:
                delays.append(remaining - upper + 2)
    return min(delays, default=0)


def _present(pool, *, win):
    if not isinstance(pool, dict):
        return False
    if win:
        runners = pool.get("runners")
        return (pool.get("pre_race") is True and isinstance(runners, dict) and bool(runners)
                and pool.get("win_status") == pool.get("place_status") == "START_SELL"
                and all(any(isinstance(row, dict) and _price(row.get(key))
                            for row in runners.values()) for key in ("win", "place")))
    return all(isinstance(pool.get(k), dict) and pool[k].get("status") == "START_SELL"
               and isinstance(pool[k].get("odds"), dict) and any(
                   _price(v) for v in pool[k]["odds"].values()) for k in ("QIN", "QPL"))


def _price(value):
    import math
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def coverage(starts, ordinary, exotic, now):
    """Count receiving selling pools, not odds validity or calibration eligibility.

    One request includes many races. Its initiating label does not indicate
    which of those races have a usable observation in an elapsed window.
    """
    from hkjc_benter_stage2 import timestamp
    if now.utcoffset() is None or not starts:
        raise ValueError("missing live timetable or timezone")
    times = {str(k): v for k, v in starts.items()}
    if len(times) != len(starts) or any(v.utcoffset() is None for v in times.values()):
        raise ValueError("invalid live timetable")
    expected = {(number, name) for number, post in times.items()
                for name, lower, _ in WINDOWS if now > post - timedelta(seconds=lower)}
    received = {}
    for kind, history in (("ordinary", ordinary), ("exotic", exotic)):
        observed = set()
        for item in history["snapshots"]:
            at = timestamp(item["captured_at"])
            if at > now:
                continue
            for number, market in item["races"].items():
                if number not in times:
                    continue
                delta = (times[number] - at).total_seconds()
                for name, lower, upper in WINDOWS:
                    if lower <= delta <= upper and (number, name) in expected and _present(
                            market, win=kind == "ordinary"):
                        observed.add((number, name))
        received[kind] = observed
    def missing(keys):
        return [f"R{n}/{label.upper()}" for n, label in sorted(
            keys, key=lambda x: (int(x[0]), -int(x[1][1:])))]
    return {"samples": len(expected), "both": len(received["ordinary"] & received["exotic"]),
            "ordinary_missing": missing(expected - received["ordinary"]),
            "exotic_missing": missing(expected - received["exotic"])}


def audit_meeting(folder, now):
    """Inspect actual timestamps against independently parsed cards, never write."""
    import re
    import json
    import sys
    from pathlib import Path
    from shared_wong_choi.immutable_snapshot import bounded_regular_read
    from shared_wong_choi.learning_racing_time import parse_hkjc_card
    from hkjc_benter_stage2 import validate_history
    extractor = str(Path(__file__).resolve().parents[1] / "hkjc_race_extractor" / "scripts")
    if extractor not in sys.path:
        sys.path.insert(0, extractor)
    import hkjc_odds_capture as source
    if folder.is_symlink():
        raise ValueError("linked meeting")
    day, venue = folder.name.split("_", 1)
    code = {"ShaTin": "ST", "HappyValley": "HV"}[venue]
    starts = {}
    for card in folder.glob("* Race * 排位表.md"):
        match = re.search(r" Race ([1-9]\d*) 排位表\.md$", card.name)
        if not match:
            raise ValueError("invalid race card name")
        n = int(match[1])
        if n in starts:
            raise ValueError("ambiguous race card")
        starts[n] = parse_hkjc_card(bounded_regular_read(card), folder.name, n)
    if not starts or sorted(starts) != list(range(1, len(starts) + 1)):
        raise ValueError("incomplete race cards")
    try:
        readiness = json.loads(bounded_regular_read(folder / "Extraction_Readiness.json"))
        expected, valid = readiness["expected_races"], readiness["racecards_valid"]
        if (type(expected) is not int or expected < 1 or type(valid) is not int
                or not 0 <= valid <= expected):
            raise ValueError("invalid readiness fields")
        reason = None
    except FileNotFoundError:
        expected = valid = None
        reason = "missing_readiness"
    except (OSError, ValueError, TypeError, KeyError):
        expected = valid = None
        reason = "invalid_readiness"
    if expected is not None and (valid < expected or sorted(starts) != list(range(1, expected + 1))):
        raise ValueError("incomplete race cards")
    # Logic files can independently expose missing cards.
    logic = set()
    for path in folder.glob("Race_*_Logic.json"):
        match = re.fullmatch(r"Race_([1-9]\d*)_Logic\.json", path.name)
        if match:
            logic.add(int(match[1]))
    if logic - starts.keys():
        raise ValueError("incomplete race cards")
    blank = {"snapshots": []}
    # Missing prices before the first window are normal. A broken history is not.
    try:
        _, ordinary = source.read_observation(folder / source.ODDS_HISTORY)
    except FileNotFoundError:
        ordinary = blank
    else:
        validate_history(ordinary, day, venue)
        if (ordinary.get("venue_code") != code or ordinary.get("scoring_input") is not False
                or type(ordinary.get("schema_version")) is not int or ordinary["schema_version"] != 1):
            raise ValueError("invalid WIN provenance")
    try:
        _, exotic = source.read_observation(folder / source.EXOTIC_HISTORY)
    except FileNotFoundError:
        exotic = blank
    else:
        source.check_exotic_history(exotic, source.exotic_identity(day, venue, code))
    for history in (ordinary, exotic):
        if any(not set(s["races"]).issubset({str(n) for n in starts}) for s in history["snapshots"]):
            raise ValueError("history extends beyond cards")
    return {**coverage(starts, ordinary, exotic, now), "timetable_verified": expected is not None, "unverified_reason": reason}
