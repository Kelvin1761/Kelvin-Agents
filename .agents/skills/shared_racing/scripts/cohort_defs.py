"""覆盤組別嘅定義（一樣嘢只准有一個標準，Kelvin 2026-11-16）。

覆盤（`post_review.py`）同 AU forward arm（`au_hypothesis_forward.py`）都用呢度嘅相隔日數分段，唔各自寫門檻。
（「同場未上過名」「大幅縮程」「休後第三仗」嘅定義喺 AU 引擎：`tags.is_venue_poor`、`stability.trip_change`、
`preparation_cycle.preparation_cycle`。）
"""
from __future__ import annotations

# (上限日數（含）, 標籤)；上一個上限（不含）至呢個上限（含）
DAYS_BINS = ((14, "隔 ≤14 日"), (35, "隔 15–35 日"), (89, "隔 36–89 日"))
DAYS_LONG_LABEL = "休 ≥90 日"


def days_bin(d) -> str | None:
    if d in (None, ""):
        return None
    try:
        d = float(d)
    except (TypeError, ValueError):
        return None
    if d <= 0:
        return None
    for upper, label in DAYS_BINS:
        if d <= upper:
            return label
    return DAYS_LONG_LABEL


def hkjc_days_from_logic(horse, race_info):
    """HKJC cohort uses the engine's date calculation, never legacy days."""
    import sys
    from pathlib import Path
    scripts = Path(__file__).resolve().parents[2] / 'hkjc_racing/hkjc_wong_choi_auto/scripts'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine._facts import days_since_last_from_dates
    detail = horse.get('recent_6_detail')
    if detail in (None, ''):
        data = horse.get('_data')
        detail = data.get('recent_6_detail') if isinstance(data, dict) else None
    return days_since_last_from_dates(race_info.get('race_date'), detail)
