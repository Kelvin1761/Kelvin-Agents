"""Data-only AU retiming of a complete, previously published card.

No source fetches, implicit update, deploy, scoring or re-sealing here.
The operator verifies source bytes, current venue, independent confirmation
and the pre-existing public snapshot before starting and again at handoff.
"""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo


def _require(ok):
    if not ok:
        raise ValueError("unverified retiming")


def _identity(clock, day, venue):
    _require(clock["venue"] == venue and clock["source"] == "sportsbet-allracing"
             and clock["abandoned"] == [] and isinstance(clock["races"], dict))
    starts, events = clock["races"], clock["events"]
    _require(isinstance(events, dict) and 1 <= len(starts) <= 25
             and set(starts) == set(events) == {str(i) for i in range(1, len(starts) + 1)})
    ids, times = [], []
    for i in range(1, len(starts) + 1):
        n = str(i)
        event, t = events[n]["id"], starts[n]
        _require(type(event) is int and event > 0 and type(t) is int
                 and datetime.fromtimestamp(t, ZoneInfo("Australia/Sydney")).date().isoformat() == day)
        ids.append(event)
        times.append(t)
    _require(len(set(ids)) == len(ids) and times == sorted(set(times)))
    return ids, times


def postponed(payload, *, day, venue, before, after, now):
    """Postpone only. No active combination, cancelled leg or past cutoff allowed."""
    _require(isinstance(now, datetime) and now.utcoffset() is not None
             and now.astimezone(ZoneInfo("Australia/Sydney")).date().isoformat() == day)
    ids, old = _identity(before, day, venue)
    new_ids, new = _identity(after, day, venue)
    _require(ids == new_ids and old[0] > now.timestamp()
             and all(x < y for x, y in zip(old, new)))
    result = deepcopy(payload)
    card = result["races"][day + "|" + venue]
    meta, = [m for m in result["meetings"] if m.get("date") == day and m.get("venue") == venue]
    _require(meta == card["meeting"] and meta["region"] == "au"
             and meta.get("first_start") == old[0] and meta.get("analysts") == ["Kelvin"]
             and set(card["races_by_analyst"]) == {"Kelvin"})
    races = card["races_by_analyst"]["Kelvin"]
    _require(isinstance(races, list) and len(races) == len(old))
    for i, race in enumerate(races):
        n = race["race_number"]
        _require(type(n) in (str, int) and str(n) == str(i + 1)
                 and type(race["start_time"]) is int and race["start_time"] == old[i]
                 and race.get("abandoned", False) is False)
        for k in ("exotic_shadow", "au_exotic_shadow", "ticket_preview"):
            if k in race:
                value = race[k]
                _require(isinstance(value, dict) and value.get("status") == "unavailable"
                         and set(value) <= {"status", "reason", "runners"})
        race["start_time"] = new[i]
    meta["first_start"] = card["meeting"]["first_start"] = new[0]
    return result


def validated_candidate(api, run, folder, live_path, output, *, day, venue, before, after, now):
    """Apply the existing input and snapshot gates before exposing a candidate."""
    import json
    import os
    import tempfile
    from pathlib import Path

    _require(api.archive_dashboard_key(folder.name) == day + "|" + venue)
    _require(not (folder / api.ANALYSIS_PENDING).exists())
    _require(api.DATA_CONTRACT.is_file())
    _require(all((folder / f"Race_{n}_Logic.json").is_file() for n in before["races"]))
    live = json.loads(live_path.read_bytes())
    candidate = postponed(live, day=day, venue=venue, before=before, after=after, now=now)
    _require(api.check_data_contract(run, [folder]) == [])
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".checking-") as tmp:
        draft = Path(tmp) / "candidate.json"
        with draft.open("x", encoding="utf-8") as file:
            json.dump(candidate, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        local_day = now.astimezone(ZoneInfo("Australia/Sydney")).date()
        snapshot = api.shrink_to_fit(run, draft, local_day)
        _require(snapshot == draft and snapshot.stat().st_size < api.MAX_UPLOAD_SNAPSHOT_MIB * 1048576)
        # The third parameter is expect_absent. No meetings are to be archived.
        _require(api.validate_snapshot(run, snapshot, [])["ok"] is True)
        _require(not snapshot.is_symlink() and json.loads(snapshot.read_bytes()) == candidate)
        # Same filesystem, atomic without replacing any existing destination.
        os.link(snapshot, output)
    return candidate
