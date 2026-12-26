"""Status shared by live ingestion and historical price validation."""


def raw_event_is_live(row: dict) -> bool:
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return False
    return any(isinstance(raw.get(key), dict) and
               str(raw[key].get("status") or "").strip().casefold() == "live"
               for key in ("event", "fixture"))
