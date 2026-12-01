"""今仗騎師之前策騎過此駒幾多次 —— HKJC 唯一標準（換騎 chip、「首次策騎」chip、騎練讀數共用）。

來源係馬匹頁**全部往績**（`hkjc_auto_orchestrator` 寫入 `_data.jockey_prior_rides`），
唔係近兩季人馬表：騎師三季前騎過，近兩季表會冇紀錄，但唔係「首次」。
舊 Logic 冇結構化欄位，就由同一份 orchestrator 寫嘅 `jockey_change_note` 讀返。
只喺換騎時有值；冇換騎／冇資料 = None。
"""
from __future__ import annotations

import re


def prior_rides_with_horse(horse: dict) -> int | None:
    data = horse.get("_data") if isinstance(horse.get("_data"), dict) else {}
    value = data.get("jockey_prior_rides")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    note = str(data.get("jockey_change_note") or "")
    if "首次合作" in note:
        return 0
    m = re.search(r"曾策此駒(\d+)次", note)
    return int(m.group(1)) if m else None
