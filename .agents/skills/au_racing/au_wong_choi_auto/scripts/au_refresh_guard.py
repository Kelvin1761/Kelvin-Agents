"""Protect existing race Logic during refresh, immediately before writing."""
import json
import os
import re
from datetime import datetime, timezone


def check_refresh_write(path):
    if os.environ.get("WC_AU_REFRESH_GUARD") != "1":
        return
    try:
        match = re.fullmatch(r"Race_(\d+)_Logic\.json", path.name)
        timetable = json.loads((path.parent / "Race_Start_Times.json").read_text(encoding="utf-8"))
        start = timetable["races"][match.group(1)]
        if not isinstance(start, (str, int, float)) or isinstance(start, bool):
            raise ValueError("unknown start")
        jump = (datetime.fromtimestamp(start, timezone.utc) if isinstance(start, (int, float))
                else datetime.fromisoformat(start.replace("Z", "+00:00")))
        if jump.tzinfo is None or jump.utcoffset() is None or jump <= datetime.now(timezone.utc):
            raise ValueError("started or unknown")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise RuntimeError(f"Refresh skipped: start time passed or unknown for {path}") from exc
