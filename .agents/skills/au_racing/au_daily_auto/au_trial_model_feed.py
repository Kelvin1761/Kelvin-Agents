"""Read-only AU TabICL trial model feed for Wong Choi Dashboard (EXP-20261222-43).

Reads sealed pre-race records from `<control_root>/au_tabicl_paper/seals` and the
optional status file. Whitelists public display fields only — never exports raw
ability scores, feature vectors, odds, SP, or mid-trial win/loss rates. The score
identity is kept for in-process version binding; the dashboard never ships it.
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_SHARED = Path(__file__).resolve().parents[2] / "shared_racing/scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from score_identity import score_key  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
TARGET_RACES = 2000
TARGET_DAYS = 40


def _read_json(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _prob(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(fv) or not 0.0 <= fv <= 1.0:
        return None
    return round(fv, 6)


def _format_race(seal: dict[str, Any]) -> dict[str, Any] | None:
    horses_raw = seal.get("horses")
    if not isinstance(horses_raw, dict) or not horses_raw:
        return None
    rows = []
    for no, info in horses_raw.items():
        if not isinstance(info, dict):
            return None
        p_win = _prob(info.get("tabicl_p_win"))
        p_top3 = _prob(info.get("tabicl_p_top3"))
        mix_p = _prob(info.get("mix_p"))
        eng_p = _prob(info.get("engine_p"))
        if None in (p_win, p_top3, mix_p, eng_p):
            return None
        rows.append({
            "no": str(no),
            "name": str(info.get("horse_name") or ""),
            "p_win": p_win,
            "p_win_sealed": float(info["tabicl_p_win"]),     # 封存原精度，重新合併用；唔出街
            "p_top3": p_top3,
            "mix_p": mix_p,
            "engine_p": eng_p,
        })
    for arm, key in (("mix", "mix_p"), ("engine", "engine_p"), ("tabicl", "p_win")):
        ordered = sorted(rows, key=lambda r: (-r[key], int(r["no"]) if r["no"].isdigit() else 999))
        for rank, row in enumerate(ordered, 1):
            row[f"rank_{arm}"] = rank
    rows.sort(key=lambda r: r["rank_mix"])
    return {
        "race": str(seal.get("race_no") or ""),
        "start_utc": str(seal.get("start_utc") or ""),
        "sealed_at": str(seal.get("sealed_at") or ""),
        # 封存嗰刻嘅原始分版本身份：dashboard 只認同一版賽卡（唔出街）
        "score_key": score_key({no: h.get("ability") for no, h in horses_raw.items()}),
        "horses": rows,
    }


def _count_missed(paper_root: Path) -> int:
    from au_tabicl_paper import _count_missed as paper_count_missed
    return paper_count_missed(paper_root)


def build(paper_root: Path, status_file: Path | None = None) -> dict[str, Any]:
    paper_root = Path(paper_root)
    seals_dir = paper_root / "seals"
    by_meeting: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    days_sealed: set[str] = set()
    races_sealed = 0

    if seals_dir.is_dir():
        for path in sorted(seals_dir.rglob("*.json")):
            seal = _read_json(path)
            if seal.get("schema") != "au-tabicl-seal/v1":
                continue
            formatted = _format_race(seal)
            if formatted is None:
                continue
            day = str(seal.get("date") or "")
            meeting = str(seal.get("meeting") or "")
            if not day or not meeting:
                continue
            days_sealed.add(day)
            races_sealed += 1
            by_meeting[(day, meeting)].append(formatted)

    meetings = []
    # 最近兩個賽日全部馬場（一日可以有十個；按馬場數封頂會漏）
    # 今日起嘅全部要：提早封存咗兩日之後，都唔可以擠走今日未開跑嘅場次
    today_date = datetime.now(SYDNEY).date()
    yesterday = (today_date - timedelta(days=1)).isoformat()
    every = sorted({day for day, _ in by_meeting}, reverse=True)
    recent_days = {*every[:2], *(day for day in every if day >= yesterday)}
    for (day, meeting) in sorted((k for k in by_meeting if k[0] in recent_days), key=lambda kv: (kv[0], kv[1]), reverse=True):
        races = sorted(by_meeting[(day, meeting)], key=lambda r: int(r["race"]) if str(r["race"]).isdigit() else 999)
        meetings.append({"date": day, "meeting": meeting, "races": races})

    status = _read_json(Path(status_file)) if status_file is not None else {}
    verdict_doc = _read_json(paper_root / "verdict.json")
    verdict = verdict_doc.get("verdict") if verdict_doc.get("verdict") in ("PASS", "撤回", "未證實") else None

    progress = {
        "races_sealed": races_sealed,
        "days_sealed": len(days_sealed),
        "races_collected": int(status.get("races_collected") or 0),
        "days_collected": int(status.get("days_collected") or 0),
        "target_races": int(status.get("target_races") or TARGET_RACES),
        "target_days": int(status.get("target_days") or TARGET_DAYS),
        "missed_races": int(status.get("missed_races") if isinstance(status.get("missed_races"), int) else _count_missed(paper_root)),
        "ready": bool(status.get("ready") or verdict is not None),
        "done": verdict is not None,
    }
    return {
        "schema": 1,
        "generated_at": datetime.now(SYDNEY).isoformat(),
        "progress": progress,
        "verdict": verdict,
        "meetings": meetings,
        "note": "試驗・唔入分・未證實；夠 2,000 場而且 40 個賽日先判一次，途中唔報勝負。",
    }
