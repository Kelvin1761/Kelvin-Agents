"""跑道轉換提示（純顯示，未入分；EXP-20261222-02）。

場地定義只用 `surface_move.surface_of／today_surface`（谷草／田草／泥地）。`surface_move` 入分組件
2026-12-17 退回時，連「泥地轉沙田草地」提示都一齊冇咗；呢度補返，條件改為近 6 仗至少 2/3 喺另一種跑道。
"""
from datetime import datetime

from .starts import is_valid_start
from .surface_move import SURFACE_NAME, surface_of, today_surface

_SHOW = {  # (方向, 近績好) → (語氣, 回放數字)；dev 2020/21–2023/24，同模型排同一名次嘅平均入位率比
    ("泥草", "田草"): ("bad", "近 6 仗主要跑泥地、今仗跑沙田草地：入位 14.2%，同名次平均 23.3%（296 匹次）"),
    ("泥草", "谷草"): ("note", "近 6 仗主要跑泥地、今仗跑跑馬地：入位 18.9%，同名次平均 22.9%（297 匹次），證據未夠"),
    ("草泥", True): ("bad", "近 6 仗主要跑草地而近績好、今仗跑泥地：入位 29.0%，同名次平均 35.4%（293 匹次）"),
}


def _date(value):
    text = str(value or "")[:10]
    for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def _place(value):
    digits = "".join(c for c in str(value or "") if c.isdigit())
    return int(digits) if digits else None


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def notice(profile, race_context, hk_starts=None):
    today, current = _date(race_context.get("race_date")), today_surface(race_context)
    if today is None or current is None:
        return None
    runs = []
    for entry in (profile or {}).get("entries") or []:
        raw = entry.get("placing_raw") or entry.get("placing") if isinstance(entry, dict) else None
        if not is_valid_start(raw):
            continue
        day, where = _date(entry.get("race_date_full") or entry.get("date")), surface_of(entry.get("venue_track"))
        if day is not None and day < today and where:   # 未知／海外場地唔計
            runs.append((day, where, _place(raw)))
    runs.sort(key=lambda r: r[0], reverse=True)
    complete = hk_starts is None or 0 < _int(hk_starts) <= len(runs)   # 往績唔齊唔准講「首跑」
    recent, on_dirt = runs[:6], current == "泥地"
    other = [r for r in recent if (r[1] == "泥地") != on_dirt]
    if len(recent) < 2 or len(other) * 3 < len(recent) * 2:
        return None
    good = sum(1 for r in other if r[2] and r[2] <= 3) * 2 >= len(other)
    shown = _SHOW.get(("草泥", good) if on_dirt else ("泥草", current))
    if not shown:   # 草轉泥而近績差：回放冇偏差，唔出標籤
        return None
    record = [r[2] for r in runs if (r[1] == "泥地") == on_dirt]
    kind = "泥地" if on_dirt else "草地"
    was = "草地" if on_dirt else "泥地"
    # 上仗已經喺今仗嗰種地面就唔叫「轉」，唔然會同轉場 chip（跑馬地轉沙田草地）打交
    label = (f"首跑{kind}" if not record and complete else
             f"{was}轉{SURFACE_NAME[current]}" if recent[0] in other else f"近仗多跑{was}")
    dirt = sum(r[1] == "泥地" for r in recent)
    return {
        "label": label, "tone": shown[0],
        "why": (f"近 {len(recent)} 仗：泥地 {dirt} 仗、草地 {len(recent) - dirt} 仗；馬匹頁{kind}往績 {len(record)} 戰 "
                f"{sum(p == 1 for p in record)} 勝、入位 {sum(1 for p in record if p and p <= 3)} 次。"
                f"{shown[1]}。未入分：扣分試過，證據未夠（EXP-20261222-02），請自行留意。"),
    }
