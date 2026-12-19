"""Attach AU exotic shadow probabilities to dashboard races without changing rankings."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

AU_EXOTIC_SHADOW_FILE = "AU_Exotic_Shadow.json"
AU_EXOTIC_POOLS = ("Q", "Duet", "Exacta", "Trifecta", "First4")


def read_au_board(meeting_dir):
    if not meeting_dir:
        return {}
    path = Path(meeting_dir) / AU_EXOTIC_SHADOW_FILE
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError, TypeError):
        return None


_MISSING = object()


def attach_au_exotic(race_dict, meeting_dir, race_no, *, board=_MISSING):
    """Read `<meeting_dir>/AU_Exotic_Shadow.json` and attach `au_exotic_shadow` to `race_dict`.

    - Missing file or unlisted race: leaves `race_dict` without `au_exotic_shadow` and does not raise.
    - Corrupt JSON / invalid structure: attaches `{"status": "error"}`.
    """
    if not isinstance(race_dict, dict):
        return race_dict
    race_dict.pop("au_exotic_shadow", None)
    if not meeting_dir or race_no is None:
        return race_dict

    doc = read_au_board(meeting_dir) if board is _MISSING else board
    if doc == {}:
        return race_dict

    if not isinstance(doc, dict):
        race_dict["au_exotic_shadow"] = {"status": "error"}
        return race_dict

    races = doc.get("races")
    if not isinstance(races, dict):
        race_dict["au_exotic_shadow"] = {"status": "error"}
        return race_dict

    entry = races.get(str(race_no))
    if entry is None:
        return race_dict
    if not isinstance(entry, dict):
        race_dict["au_exotic_shadow"] = {"status": "error"}
        return race_dict

    payload = {"status": str(entry.get("status") or "error")}
    if payload["status"] == "ok":
        try:
            from .ticket_display import _check_au_field, _field
            _check_au_field(entry, _field(race_dict))
        except (ValueError, TypeError, KeyError, AttributeError, ImportError, OverflowError):
            race_dict["au_exotic_shadow"] = {
                "status": "field_changed", "fixed_q_status": {"status": "invalid"}}
            return race_dict
    if entry.get("source") is not None:
        payload["source"] = entry["source"]
    if entry.get("reason") is not None:
        payload["reason"] = entry["reason"]
    for key in ("sealed_at", "race_start", "quote_captured_at"):
        if isinstance(entry.get(key), str):
            payload[key] = entry[key]
    if isinstance(entry.get("lambdas"), list):
        payload["lambdas"] = list(entry["lambdas"])
    if isinstance(entry.get("runners"), list):
        payload["runners"] = [dict(r) for r in entry["runners"] if isinstance(r, dict)]
    for pool in AU_EXOTIC_POOLS:
        rows = entry.get(pool)
        if isinstance(rows, list):
            payload[pool] = [dict(r) for r in rows if isinstance(r, dict)]

    # Inspect the private book here, then retain only a small display verdict.
    # The current official start is attached later; ticket_display checks it again.
    if entry.get("fixed_q_evidence"):
        try:
            from .ticket_display import _au_quotes, _field, _fixed_q_status, _stamp
            folder = Path(meeting_dir).name
            day = folder[:10]
            venue = re.sub(r"\s+Race\s+\d+.*$", "", folder[11:], flags=re.I)
            _au_quotes(entry, _field(race_dict))
            off = _stamp(entry["race_start"])
            status = _fixed_q_status(entry, day=day, venue=venue, number=race_no,
                                     start=off, now=datetime.now(timezone.utc))
            if status.get("status") in ("verified", "stale"):
                status.update(day=day, venue=venue, race_number=str(race_no),
                              race_start=entry["race_start"])
            payload["fixed_q_status"] = status
        except (ValueError, TypeError, KeyError, AttributeError, ImportError, OverflowError):
            payload["fixed_q_status"] = {"status": "invalid"}
    race_dict["au_exotic_shadow"] = payload
    return race_dict
