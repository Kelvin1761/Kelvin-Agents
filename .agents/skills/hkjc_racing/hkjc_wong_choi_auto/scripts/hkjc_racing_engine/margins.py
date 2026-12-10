"""HKJC 顯示／抽取馬位標準；未知及開放式「多個馬位」回 None。

待 PR-B（入分，要 A/B＋golden）：_facts._margin_to_float、
_facts._parse_margin_length、_facts.margin_behind、hkjc_profile_scraper.parse_margin_cn、
_distance_v2_parse_margin；reflector 複本及研究語料亦須另行評估。
"""
from __future__ import annotations

import re

MARGIN_TOKENS = {
    **dict.fromkeys(("鼻", "鼻位", "馬鼻", "N", "NOSE", "NS"), 0.05),
    **dict.fromkeys(("短頭", "短頭位", "短馬頭", "短馬頭位", "SH", "S/H", "SHORT HEAD"), 0.1),
    **dict.fromkeys(("頭", "頭位", "馬頭", "馬頭位", "一頭", "HD", "HEAD"), 0.2),
    **dict.fromkeys(("頸", "頸位", "馬頸", "NK", "NECK"), 0.25),
    **dict.fromkeys(("平頭", "平頭馬", "DH"), 0.0),
    **dict.fromkeys(("半", "半個馬位"), 0.5),
}
# 海外表既有英文碼，保留來源所用拼寫。
MARGIN_CODES = {"馬頭": "Hd", "短馬頭": "SH", "馬頸": "Nk", "馬鼻": "Nose", "長馬頭": "LHd", "長馬頸": "LNk", "平頭": "DH", "Head": "Head", "頭位": "Hd", "短頭位": "SH", "頸位": "Nk", "鼻位": "Ns", "短馬頭位": "SH", "平頭馬": "DH", "多個馬位": "Dist"}
_UNICODE_FRACTIONS = {"⅛": "1/8", "¼": "1/4", "⅜": "3/8", "½": "1/2", "⅝": "5/8", "¾": "3/4", "⅞": "7/8"}


def to_lengths(text) -> float | None:
    raw = str(text if text is not None else "").strip().upper()
    if raw in MARGIN_TOKENS:
        return MARGIN_TOKENS[raw]
    raw = re.sub(r"(?:馬位|L+)$", "", raw).strip()
    for char, fraction in _UNICODE_FRACTIONS.items():
        if char in raw:
            raw = raw.replace(char, ("-" if raw.index(char) else "") + fraction)
    m = re.fullmatch(r"(?:(\d+)(?:\s*[-又 ]\s*(\d+)/(\d+))?|(\d+)/(\d+))", raw)
    if not m:
        return None
    a, b, c, d, e = m.groups()
    try:
        return float(int(d) / int(e) if d else int(a) + (int(b) / int(c) if b else 0))
    except ZeroDivisionError:
        return None
