"""Single visitor classification: official category first, legacy code fallback."""
import re


def is_foreign(horse: dict) -> bool:
    info = horse.get("foreign_assessment") or {}
    data = horse.get("_data") or {}
    for source in (horse, info, data):
        for key in ("import_category", "visiting_category"):
            value = str(source.get(key) or "").strip().upper()
            if value and value not in ("-", "--", "N/A", "UNKNOWN"):
                return value == "VIS"
    code = str(horse.get("horse_code") or horse.get("hkjc_horse_id") or "").upper()
    match = re.search(r"[A-Z](\d{3})$", code)
    return bool(match and int(match.group(1)) >= 800)


def unobserved_trackwork(horse: dict) -> bool:
    """Only label an explicitly missing local record, never infer from silence."""
    tw = horse.get("trackwork")
    return is_foreign(horse) and isinstance(tw, dict) and tw.get("status") == "missing"
