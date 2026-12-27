"""退款優惠精選（EXP-20261222-23）公開輸出：直接讀場次資料夾，每次出版重建；唔寫任何檔。"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


MAX_EPOCH = 32_503_680_000  # 公元 3000 年
THIRD_REFUND_RUNNERS = 8        # 跑第 3 都退嘅最少匹數；頁面淨係讀 `third_refund`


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


def _captured(snap):
    """記錄時間；冇時區當悉尼（寫入嗰部機嘅時間），讀唔到就 None。"""
    try:
        at = datetime.fromisoformat(snap["captured_at"].replace("Z", "+00:00"))
        return (at if at.utcoffset() is not None else at.replace(tzinfo=ZoneInfo("Australia/Sydney"))).timestamp()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def _latest_scratched(folder, *, strict=False):
    """每場各自最近一張有報價或名單嘅快照：{場次: (記錄時間, {馬號})}。壞咗嘅快照略過，唔影響其他。"""
    out = {}
    doc = _read(folder / "Odds.json")
    if strict and (doc.get("unreadable") or not isinstance(doc.get("snapshots"), list)):
        raise OSError(f"Cannot read odds: {folder}")
    snaps = doc.get("snapshots")
    timed = [(at, s) for s in (snaps if isinstance(snaps, list) else []) if isinstance(s, dict) and (at := _captured(s)) is not None]
    for at, snap in sorted(timed, key=lambda x: x[0]):
        fields = snap.get("field")
        quoted = snap.get("races")
        for no in quoted if isinstance(quoted, dict) else ():
            out[str(no)] = (at, None)
        for no, field in fields.items() if isinstance(fields, dict) else ():
            if isinstance(field, dict) and "scratched" in field:
                nums = field["scratched"]
                valid = isinstance(nums, list) and all(type(n) in (int, str) and re.fullmatch(r"[0-9]+", str(n)) and int(n) > 0 for n in nums)
                nums = {str(int(n)) for n in nums} if valid else set()
                # 同一張快照標咗退出但仲有獨贏價，或者名單有兩個同號：分唔到邊匹退出，當未核實（12-23 Hobart R3 12 號）
                prices = quoted.get(no) if isinstance(quoted, dict) else None
                priced = {str(n) for n, row in prices.items() if isinstance(row, dict)
                          and any(str(k).endswith("FixedWin") and _is_price(v) for k, v in row.items())} if isinstance(prices, dict) else set()
                runners = [str(n) for n in field.get("runners") or []] if isinstance(field.get("runners"), list) else []
                clash = nums & priced or any(runners.count(n) > 1 for n in nums)
                out[str(no)] = (at, nums if valid and not clash else None)
    if strict and not out:
        raise OSError(f"No verified scratching list: {folder}")
    return out


def _start(value):
    """合理嘅開跑時間先用；離譜數字會令瀏覽器顯示唔到成頁。"""
    return value if type(value) in (int, float) and 0 < value < MAX_EPOCH else None


def late_scratched(root, days, *, errors=None):
    """`days`（頁面上有嘅賽日）每場最新退出馬：{(日期, 馬場, 場次): {馬號}}。

    分析未重跑之前，精選同試驗頁都要認到。唔用悉尼「今日」切：西澳夜場過咗悉尼午夜仲跑緊，
    而琴日嘅精選仲喺頁面度，退出咗嘅馬唔可以過咗夜又出返嚟。
    """
    root = Path(root)
    out, failed = {}, set()
    for base in (root / "Archive", root):
        for folder in sorted(base.iterdir()) if base.is_dir() else ():
            match = re.match(r"(\d{4}-\d{2}-\d{2}) (.+) Race \d+-\d+$", folder.name)
            if match and match[1] in days:
                # 同一場有兩份資料就用較新嗰張；新嘅寫明冇退出，都要蓋過舊名單。
                try:
                    lists = _latest_scratched(folder, strict=True)
                except OSError as exc:
                    failed.add((match[1], match[2]))
                    if errors is not None:
                        errors.append(str(exc))
                    continue
                for no, seen in lists.items():
                    if seen[1] is None and errors is not None:
                        errors.append(f"Invalid scratching list: {folder}, race {no}")
                    key = (match[1], match[2], no)
                    if key not in out or seen[0] >= out[key][0]:
                        out[key] = seen
    return {key: nums for key, (_, nums) in out.items() if nums is not None and key[:2] not in failed}


def refund_days(root, now=None):
    """退款頁要嘅賽日：今日（悉尼）起有資料夾嘅日子。"""
    root = Path(root)
    today = (now or datetime.now(ZoneInfo("Australia/Sydney"))).date().isoformat()
    return {p.name[:10] for base in (root, root / "Archive") if base.is_dir() for p in base.iterdir() if p.name[:10] >= today}


def build(root, status_file, *, tier=lambda venue: "country", now=None, scratched=None):
    """今日起每個馬場每場一行。`sealed` 優先；未封存就用暫定。

    `scratched`：同一次生成已經讀好嘅 `late_scratched()` 結果（精選用同一份）；冇就自己讀。
    """
    root = Path(root)
    now = now or datetime.now(ZoneInfo("Australia/Sydney"))
    today = now.date().isoformat()
    meetings, seen = [], set()
    latest = late_scratched(root, refund_days(root, now)) if scratched is None else scratched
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
            scratched = {no: nums for (day, venue, no), nums in latest.items() if day == match[1] and venue == match[2]}
            races = []
            for no in sorted((times.get("races") or {}), key=int):
                item = sealed.get(no) or preview.get(no) or {"status": "no_pick", "reason": "no_prices"}
                start = _start(times["races"][no])
                row = {"race": int(no), "start_time": start, "final": no in sealed}
                if no in {str(n) for n in times.get("abandoned") or []}:
                    row["reason"] = "abandoned"
                elif sealed_doc.get("unreadable"):
                    row["reason"] = "unreadable"
                elif no not in sealed and start is not None and start <= now.timestamp():
                    row["reason"] = "not_sealed"
                elif item.get("horse_number") and no not in scratched and settled.get(no, {}).get("result") in (None, "pending"):
                    row["reason"] = "unverified_scratches"
                elif item.get("horse_number") and not _is_price(item.get("price")):
                    row["reason"] = "missing_price"
                elif item.get("horse_number"):
                    out = scratched.get(no, set())
                    active = [str(n) for n in item.get("active_numbers") or [] if str(n) not in out]
                    runners = settled.get(no, {}).get("actual_runners") or len(active) or item.get("runners")
                    known = type(runners) is int
                    row.update(number=str(item["horse_number"]), name=item.get("horse_name") or "", price=item["price"],
                               price_at=item.get("price_captured_at"), runners=runners,
                               third_refund=known and runners >= THIRD_REFUND_RUNNERS,
                               third_refund_edge=known and runners == THIRD_REFUND_RUNNERS,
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
