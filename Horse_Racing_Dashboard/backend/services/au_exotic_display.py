"""Attach AU exotic shadow probabilities to dashboard races without changing rankings."""
import json
from pathlib import Path

AU_EXOTIC_SHADOW_FILE = "AU_Exotic_Shadow.json"
AU_EXOTIC_POOLS = ("Q", "Duet", "Exacta", "Trifecta", "First4")


def attach_au_exotic(race_dict, meeting_dir, race_no):
    """Read `<meeting_dir>/AU_Exotic_Shadow.json` and attach `au_exotic_shadow` to `race_dict`.

    - Missing file or unlisted race: leaves `race_dict` without `au_exotic_shadow` and does not raise.
    - Corrupt JSON / invalid structure: attaches `{"status": "error"}`.
    """
    if not isinstance(race_dict, dict):
        return race_dict
    race_dict.pop("au_exotic_shadow", None)
    if not meeting_dir or race_no is None:
        return race_dict

    path = Path(meeting_dir) / AU_EXOTIC_SHADOW_FILE
    if not path.is_file():
        return race_dict

    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        race_dict["au_exotic_shadow"] = {"status": "error"}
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
    if entry.get("source") is not None:
        payload["source"] = entry["source"]
    if entry.get("reason") is not None:
        payload["reason"] = entry["reason"]
    if isinstance(entry.get("lambdas"), list):
        payload["lambdas"] = list(entry["lambdas"])
    if isinstance(entry.get("runners"), list):
        payload["runners"] = [dict(r) for r in entry["runners"] if isinstance(r, dict)]
    for pool in AU_EXOTIC_POOLS:
        rows = entry.get(pool)
        if isinstance(rows, list):
            payload[pool] = [dict(r) for r in rows if isinstance(r, dict)]

    race_dict["au_exotic_shadow"] = payload
    return race_dict
