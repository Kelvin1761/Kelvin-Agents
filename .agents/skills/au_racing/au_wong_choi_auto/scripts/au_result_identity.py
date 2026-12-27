"""AU venue identity：唯一判場名同別名嘅入口。

賽果配對（`select_venue_rows`）只認完全相同；`venue_alias` 只認逐對審核過嘅綁定，
而且要 caller 另有佐證先當同一場。冇前綴／子串估名，冇跨場地後備。
"""
from __future__ import annotations
import re


def normalize_venue_name(value: object) -> str:
    """Remove case/punctuation and meeting decoration, preserving venue tokens.

    Heath, Hillside, Lakeside, Gardens, Synthetic, Acton and Scarpside remain
    part of identity. A shortened name requires a separately audited binding;
    it cannot be guessed from a substring or the other venues in a result pool.
    """
    text = str(value or "").strip().casefold()
    text = re.sub(r"^\d{4}-\d{2}-\d{2}[ _]+", "", text)
    text = re.sub(r"[ _]+race[ _]+\d+(?:-\d+)?$", "", text)
    return re.sub(r"[^a-z0-9]+", "", text)


#: 經審核嘅場名綁定（逐對加，唔准用前綴／子串估）。綁定只代表「可能係同一場」：
#: 用嘅地方一定要另外有同日、同場號、同出賽名單或 event ID 佐證，先可以當同一場。
#: Gold Coast／Gold Coast Poly、Sandown Hillside／Sandown Lakeside 係唔同場，永遠唔入呢度。
AUDITED_VENUE_ALIASES = frozenset({
    ("sandown", "sandownhillside"), ("sandown", "sandownlakeside"),
    ("murraybridge", "murraybdge"),
    # I353（2026-12-26）：Sportsbet 頁／AllRacing 用全名，我哋時間表用短名
    ("morphettville", "morphettvilleparks"), ("esperance", "esperancebay"),
    # 2026-12-08、12-12、12-27：頁面用內圈跑道名 Beaumont，AllRacing 叫 Newcastle，成日冇賠率
    ("beaumont", "newcastle"),
})


def venue_alias(a: object, b: object) -> bool:
    """兩個（唔相同嘅）場名係咪經審核嘅別名對。相同名唔算別名，由 caller 自己判。"""
    x, y = normalize_venue_name(a), normalize_venue_name(b)
    return bool(x and y and x != y) and ((x, y) in AUDITED_VENUE_ALIASES
                                         or (y, x) in AUDITED_VENUE_ALIASES)


def select_venue_rows(rows, venue: object):
    target = normalize_venue_name(venue)
    if not target:
        return []
    return [row for row in rows
            if normalize_venue_name(row.get("track") or row.get("track_slug")) == target]
