"""Strict classification of HKJC result status codes.

正規化只做 strip()+upper()，唔刪標點：實際賽果檔只見 `WV`／`WV-A`（Opus 2026-12-16 查）。
`S...C.R...`、`W.V.` 呢類模糊碼一律 unknown → 停止結算。
"""

SCRATCHED = frozenset({'WV', 'WV-A', 'WX', 'WX-A', 'SCR'})


def classify(raw):
    if raw is None:
        return 'unknown'
    value = str(raw).strip().upper()
    if value in SCRATCHED:
        return 'scratched'
    if value and value.isascii() and value.isdigit():
        return 'ran'
    return 'unknown'
