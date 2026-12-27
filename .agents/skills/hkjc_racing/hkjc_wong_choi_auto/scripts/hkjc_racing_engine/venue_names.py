"""香港場地名單一標準：HV／HappyValley／Happy Valley → 跑馬地；ST／ShaTin／Sha Tin → 沙田；其他 = 原樣。

審計 #7：主引擎（_facts）認得英文代碼，但檔位 × 跑法、轉場只認中文，
同一場 `HV` 會套沙田直路檔位表、轉場變冇旗。入口統一用呢個。
"""
from __future__ import annotations

HAPPY_VALLEY = "跑馬地"
SHA_TIN = "沙田"


def canonical_venue(value) -> str:
    """返回「跑馬地」／「沙田」；認唔到就返回原字串（去頭尾空白），唔估。"""
    text = str(value or "").strip()
    compact = text.replace(" ", "").replace("_", "").casefold()
    if (HAPPY_VALLEY in text or SHA_TIN in text) and ("全天候" in text or "泥" in text or "AWT" in text.upper() or "ALL WEATHER" in text.upper()):
        return text
    if "shatin" in compact and ("awt" in compact or "allweather" in compact or "全天候" in text or "泥" in text):
        return "沙田全天候"
    if HAPPY_VALLEY in text or compact in ("hv", "happyvalley"):
        return HAPPY_VALLEY
    if SHA_TIN in text or (compact == "st" or "shatin" in compact):
        return SHA_TIN
    return text
