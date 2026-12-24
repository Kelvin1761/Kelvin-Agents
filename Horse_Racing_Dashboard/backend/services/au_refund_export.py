"""退款優惠精選（EXP-20261222-23）公開輸出：直接讀場次資料夾，每次出版重建；唔寫任何檔。"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def _read(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"unreadable": True}


def _is_price(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 1


def _latest_scratched(folder):
    """每場各自最近一張有名單嘅快照。"""
    out = {}
    for snap in sorted((s for s in _read(folder / "Odds.json").get("snapshots") or [] if isinstance(s, dict)),
                       key=lambda s: str(s.get("captured_at"))):
        for no, field in (snap.get("field") or {}).items():
            if isinstance(field, dict) and isinstance(field.get("scratched"), list):
                out[str(no)] = {str(n) for n in field["scratched"]}
    return out


def late_scratched(root, *, now=None):
    """今日起每場最新退出馬：{(日期, 馬場, 場次): {馬號}}。分析未重跑之前，精選同試驗頁都要認到。"""
    root = Path(root)
    today = (now or datetime.now(ZoneInfo("Australia/Sydney"))).date().isoformat()
    out = {}
    for base in (root / "Archive", root):
        for folder in sorted(base.iterdir()) if base.is_dir() else ():
            match = re.match(r"(\d{4}-\d{2}-\d{2}) (.+) Race \d+-\d+$", folder.name)
            if match and match[1] >= today:
                out.update({(match[1], match[2], no): nums for no, nums in _latest_scratched(folder).items() if nums})
    return out


def build(root, status_file, *, tier=lambda venue: "country", now=None):
    """今日起每個馬場每場一行。`sealed` 優先；未封存就用暫定。"""
    root = Path(root)
    now = now or datetime.now(ZoneInfo("Australia/Sydney"))
    today = now.date().isoformat()
    meetings, seen = [], set()
    for base in (root, root / "Archive"):
        for folder in sorted(base.iterdir()) if base.is_dir() else ():
            match = re.match(r"(\d{4}-\d{2}-\d{2}) (.+) Race \d+-\d+$", folder.name)
            if not match or match[1] < today or folder.name in seen or (folder / ".analysis_pending").exists():
                continue
            seen.add(folder.name)
            sealed_doc = _read(folder / "AU_Refund_Pick.json")
            sealed = sealed_doc.get("races") or {}
            preview = _read(folder / "AU_Refund_Pick_Preview.json").get("races") or {}
            times = _read(folder / "Race_Start_Times.json")
            settled = {str(r.get("race")): r for r in _read(folder / "AU_Refund_Pick_Settlement.json").get("rows") or []}
            scratched = _latest_scratched(folder)
            races = []
            for no in sorted((times.get("races") or {}), key=int):
                item = sealed.get(no) or preview.get(no) or {"status": "no_pick", "reason": "no_prices"}
                start = times["races"][no]
                row = {"race": int(no), "start_time": start, "final": no in sealed}
                if no in {str(n) for n in times.get("abandoned") or []}:
                    row["reason"] = "abandoned"
                elif sealed_doc.get("unreadable"):
                    row["reason"] = "unreadable"
                elif no not in sealed and isinstance(start, (int, float)) and start <= now.timestamp():
                    row["reason"] = "not_sealed"
                elif item.get("horse_number") and not _is_price(item.get("price")):
                    row["reason"] = "missing_price"
                elif item.get("horse_number"):
                    out = scratched.get(no, set())
                    active = [str(n) for n in item.get("active_numbers") or [] if str(n) not in out]
                    row.update(number=str(item["horse_number"]), name=item.get("horse_name") or "", price=item["price"],
                               price_at=item.get("price_captured_at"), runners=settled.get(no, {}).get("actual_runners") or len(active) or item.get("runners"),
                               scratched=str(item["horse_number"]) in out, result=settled.get(no, {}).get("result", "pending"))
                else:
                    row["reason"] = item.get("reason") or "no_prices"
                races.append(row)
            if races:
                meetings.append({"date": match[1], "venue": match[2], "tier": tier(match[2]), "races": races})
    status = _read(status_file)
    board = {k: status.get(k) for k in ("bets", "days", "pending", "void", "excluded", "metrics", "by_field", "target_races", "ready")}
    if status.get("errors"):
        board["error"] = True
    return {"status": "ok", "meetings": meetings, "board": board if status else None}
