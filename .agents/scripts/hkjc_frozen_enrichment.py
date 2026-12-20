"""Per-race inputs for the two observational start-count rebuilds.

Only race-day Facts and Auto write these short-lived files in the existing run's
private stats directory. The two rebuilds must never fetch data, consult a
different cache version, or fill a gap the original process did not see.
"""
from __future__ import annotations

import fcntl
import hashlib
from contextlib import contextmanager
import json
import os
import tempfile
from pathlib import Path

_MAX_BYTES = 16 * 1024 * 1024


def _encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _inputs(guide, date, race, horses, ids, lines):
    guide = Path(guide)
    if type(race) is not int or race < 1 or not guide.parent.name.startswith(date + "_"):
        raise ValueError("invalid meeting or race")
    # The formguide alone cannot identify a racecard substitution.
    field = {str(h["num"]): [h["name"], ids.get(h["num"])] for h in horses}
    if not field or len(field) != len(horses):
        raise ValueError("empty or duplicate field")
    return {"schema": 1, "meeting": guide.parent.name, "race": race, "day": date,
            "guide": hashlib.sha256(guide.read_bytes()).hexdigest(), "field": field,
            "lines": bool(lines)}


def _target(root, race):
    path = Path(root)
    if not path.is_absolute() or not path.is_dir() or path.is_symlink():
        raise ValueError("invalid temporary stats directory")
    return path / f"enrichment-{race}.json"


@contextmanager
def _race_lock(dest):
    # Both readers and writers serialize so a conflicting retry cannot race a
    # replay that is currently checking the persistent conflict marker.
    with open(dest.with_suffix('.lock'), 'a+b') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _conflict(dest):
    return dest.with_suffix('.conflict')


def capture(root, args, profiles, form_lines):
    identity = _inputs(*args)
    dest = _target(root, identity["race"])
    # Exclude diagnostic queries containing datetimes. Only the existing four
    # rendered fields are used by generate_horse_block.
    lines = {str(k): {f: data[f] for f in ("table_lines", "rating", "stats", "as_of_date")}
             for k, data in form_lines.items()}
    payload = {"source": identity, "profiles": {str(k): v for k, v in profiles.items()},
               "form_lines": lines}
    _store(dest, payload)


def _store(dest, payload):
    encoded = _encoded({"payload": payload, "sha256": hashlib.sha256(_encoded(payload)).hexdigest()})
    # Unique per run and race. Concurrent duplicate injectors cannot overwrite
    # a file that has already been used for a different race.
    with _race_lock(dest):
        if len(encoded) > _MAX_BYTES:
            _conflict(dest).touch(exist_ok=True)
            raise ValueError("frozen input too large")
        if _conflict(dest).exists():
            raise ValueError("conflicting frozen capture")
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".enrichment-") as f:
            f.write(encoded)
            f.flush()
            try:
                os.link(f.name, dest)
            except FileExistsError:
                if not dest.is_symlink() and dest.is_file() and dest.stat().st_size <= _MAX_BYTES and dest.read_bytes() == encoded:
                    return
                # Never replace the first snapshot; permanently invalidate both
                # replay arms when another capture saw different information.
                _conflict(dest).touch(exist_ok=True)
                raise ValueError("conflicting frozen capture")


def replay(root, args, filter_profile):
    identity = _inputs(*args)
    source = _target(root, identity["race"])
    with _race_lock(source):
        return _replay_locked(source, identity, filter_profile)


def _load_locked(source, identity):
    if (_conflict(source).exists() or source.is_symlink() or not source.is_file() or source.stat().st_size > _MAX_BYTES
            or not (source.parent / ".complete").is_file()):
        raise ValueError("missing or invalid frozen inputs")
    wrapper = json.loads(source.read_bytes())
    payload = wrapper["payload"]
    if (hashlib.sha256(_encoded(payload)).hexdigest() != wrapper["sha256"]
            or payload["source"] != identity):
        raise ValueError("frozen inputs changed")
    return payload


def _replay_locked(source, identity, filter_profile):
    payload = _load_locked(source, identity)
    profiles, lines = payload["profiles"], payload["form_lines"]
    if (not isinstance(profiles, dict) or not isinstance(lines, dict) or
            not lines.keys() <= profiles.keys() <= identity["field"].keys()):
        raise ValueError("invalid frozen field")
    for number, profile in profiles.items():
        name, horse_id = identity["field"][number]
        if (not horse_id or profile["name"] != name or profile["horse_id"] != horse_id
                or profile.get("error") or filter_profile(profile, identity["day"]) != profile):
            raise ValueError("frozen horse identity or history mismatch")
    if any(not identity["lines"] or row["as_of_date"] != identity["day"] for row in lines.values()):
        raise ValueError("frozen form line date mismatch")
    return ({int(k): v for k, v in profiles.items()}, {int(k): v for k, v in lines.items()})


def _auto_identity(root, race_file, horses, day):
    import re
    from hkjc_racing_engine.rating_manage import valid_profile_id

    race_file = Path(race_file)
    match = re.fullmatch(r"Race_([1-9]\d*)_Logic\.json", race_file.name)
    if not match or not day or not race_file.parent.name.startswith(day.isoformat() + "_"):
        raise ValueError("invalid auto comparison race")
    race = int(match[1])
    field = {}
    ids = set()
    for no, horse in horses.items():
        tw = horse.get("trackwork")
        track = tw.get("horseid") if isinstance(tw, dict) else None
        card, name = horse.get("hkjc_horse_id"), horse.get("horse_name")
        hid = track or card
        if (not name or not valid_profile_id(hid or "") or (track and card and track != card)
                or hid in ids or str(no) in field):
            raise ValueError("ambiguous auto comparison identity")
        ids.add(hid)
        field[str(no)] = [name, card, track]
    if not field:
        raise ValueError("empty auto comparison field")
    source = {"schema": 1, "day": day.isoformat(), "race": race,
              "meeting": race_file.parent.name, "field": field}
    return _target(root, race).with_name(f"auto-profiles-{race}.json"), source


def _check_auto(source, profiles):
    from hkjc_racing_engine.rating_manage import _date
    day = _date(source["day"])
    names = {track or card: name for name, card, track in source["field"].values()}
    if not isinstance(profiles, dict) or profiles.keys() != names.keys():
        raise ValueError("incomplete auto profile observation")
    for hid, profile in profiles.items():
        if profile is None:  # original call failed, replay the same absence
            continue
        if (not isinstance(profile, dict) or profile.get("horse_id") != hid
                or not isinstance(profile.get("entries"), list)
                or (profile.get("name") and profile["name"] != names[hid])
                or (profile["entries"] and not profile.get("name"))):
            raise ValueError("auto profile identity mismatch")
        for row in profile["entries"]:
            short = _date(row.get("date"))
            if short is None or short >= day or (row.get("race_date_full") and
                                                  _date(row["race_date_full"]) != short):
                raise ValueError("auto profile outside historical cutoff")


def capture_auto(root, race_file, horses, day, profiles):
    # Auto reads profiles again after the Facts stage. Never substitute the
    # first stage's cache for the response actually observed by this reader.
    dest, identity = _auto_identity(root, race_file, horses, day)
    try:
        _check_auto(identity, profiles)
        _store(dest, {"source": identity, "profiles": profiles})
    except Exception:
        with _race_lock(dest):
            _conflict(dest).touch(exist_ok=True)
        raise


def replay_auto(root, race_file, horses, day):
    path, identity = _auto_identity(root, race_file, horses, day)
    with _race_lock(path):
        profiles = _load_locked(path, identity)["profiles"]
        _check_auto(identity, profiles)

    def lookup(hid):
        if profiles[hid] is None:
            raise LookupError("auto profile unavailable in original run")
        return profiles[hid]

    return lookup
