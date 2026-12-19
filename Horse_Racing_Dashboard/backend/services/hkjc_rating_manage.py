"""HKJC 評分管理訊號（未入分）—— dashboard 讀取層。

刻意放喺 parser_hkjc 之外：parser 唔准 import 評分引擎（權重一定要嚟自報告本身，
見 test_hkjc_weights_come_from_the_report_not_the_live_engine）。呢度只用引擎嘅
rating_manage 定義（EXP-20261218-04 同一份），唔讀任何權重。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from functools import lru_cache


@lru_cache(maxsize=1)  # One full history table at a time on the 8 GB scheduler.
def _history_for_day(path, mtime_ns, size, inode, day):
    from hkjc_racing_engine.rating_manage import trainer_drop_rates
    table = json.loads(Path(path).read_text(encoding="utf-8"))
    profiles = table.get("horses") if isinstance(table, dict) and table.get("version") == 1 else {}
    if not isinstance(profiles, dict):
        profiles = {}
    return profiles, trainer_drop_rates(profiles.values(), day)


def load_rating_manage(analysis_path: Path) -> dict[int, dict]:
    """Use aligned engine history only; missing values stay unknown."""
    scripts = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.rating_manage import observations, _date, _number, valid_profile_id
    from hkjc_racing_engine.starts import is_valid_start
    import wongchoi_paths
    path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return {}
        race = payload.get("race_analysis") or {}
        race_date = race.get("race_date") if isinstance(race, dict) else None
    except (OSError, ValueError, TypeError):
        return {}
    try:
        history_path = Path(wongchoi_paths.HK_RACING) / "HKJC_Sections" / "rating_history.json"
        stat = history_path.stat()
        profiles, trainer_rates = _history_for_day(str(history_path), stat.st_mtime_ns, stat.st_size, stat.st_ino, str(race_date))
    except (OSError, ValueError, TypeError, AttributeError):
        profiles, trainer_rates = {}, {}
    out = {}
    for number, horse in (payload.get("horses") or {}).items():
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        if not isinstance(horse, dict):
            continue
        data = horse.get("_data") or {}
        if not isinstance(data, dict):
            continue
        ratings = re.split(r"\s*→\s*", str(data.get("rating_trend") or ""))
        ratings = [int(v) if v.isdigit() else None for v in ratings]
        runs = []
        for part in str(data.get("recent_6_detail") or "").split("|"):
            m = re.search(r"第(\d+)仗\((\d{2}/\d{2}/\d{4})[^)]*\):\s*(\S+?)名\s*([^\s]*)", part)
            if not m:
                continue
            i = int(m.group(1)) - 1
            runs.append({"date": m.group(2), "rating": ratings[i] if i < len(ratings) else None,
                         "lbw": "0" if m.group(3) == "1" else m.group(4)})
        result = observations(data.get("current_rating"), race_date, runs)
        hid = str(horse.get("hkjc_horse_id") or "").strip().upper()
        tw = horse.get("trackwork") or {}
        tw_id = str(tw.get("horseid") or "").strip().upper() if isinstance(tw, dict) else ""
        history = profiles.get(hid) if valid_profile_id(hid) and (not tw_id or tw_id == hid) else None
        histories = [history]
        snapshot = data.get("rating_history")
        if (valid_profile_id(hid) and isinstance(snapshot, dict) and snapshot.get("horse_id") == hid
                and tw_id == hid and isinstance(snapshot.get("entries"), list)):
            histories.insert(0, snapshot["entries"])
        today = _date(race_date)
        for history in histories:
            if isinstance(history, list) and today:
                past = [r for r in history if isinstance(r, dict) and _date(r.get("date")) and _date(r.get("date")) < today]
                known_days = [_date(r.get("date")) for r in history if isinstance(r, dict)]
                known_days = [day for day in known_days if day and day < today]
                if len(set(known_days)) != len(known_days):
                    past = []
                past.sort(key=lambda r: _date(r.get("date")), reverse=True)
                profile = data.get("profile_runs") or []
                if len(profile) == 6 and len(past) >= 6:
                    pairs = []
                    for row in profile:
                        if not isinstance(row, dict):
                            break
                        placing = str(row.get("placing_raw") or row.get("placing") or "").strip().upper()
                        if not is_valid_start(placing):
                            break
                        day = _date(row.get("race_date_full") or row.get("date"))
                        rating = _number(row.get("rating"))
                        if day is None or day >= today or rating is None:
                            break
                        pairs.append((day, rating))
                    if len(pairs) == 6 and len({x[0] for x in pairs}) == 6 and pairs == [(_date(r.get("date")), _number(r.get("rating"))) for r in past[:6]]:
                        extended = observations(data.get("current_rating"), race_date, past)
                        result["first_drop"] = extended["first_drop"]
                        result["second_drop"] = extended["second_drop"]
                        break
        trainer = str(horse.get("trainer") or data.get("trainer") or "").strip()
        if trainer and today and profiles:
            rate, n, latest = trainer_rates.get(trainer, (None, 0, None))
            if rate is not None:
                result["trainer_drop_rate"] = rate
                result["trainer_drop_n"] = n
                result["trainer_drop_last_date"] = latest
        out[number] = result
    return out
