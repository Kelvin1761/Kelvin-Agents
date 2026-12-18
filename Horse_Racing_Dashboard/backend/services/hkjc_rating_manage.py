"""HKJC 評分管理訊號（未入分）—— dashboard 讀取層。

刻意放喺 parser_hkjc 之外：parser 唔准 import 評分引擎（權重一定要嚟自報告本身，
見 test_hkjc_weights_come_from_the_report_not_the_live_engine）。呢度只用引擎嘅
rating_manage 定義（EXP-20261218-04 同一份），唔讀任何權重。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def load_rating_manage(analysis_path: Path) -> dict[int, dict]:
    """Use aligned engine history only; missing values stay unknown."""
    scripts = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from hkjc_racing_engine.rating_manage import observations
    path = analysis_path.with_name(analysis_path.name.replace("_Auto_Analysis.md", "_Logic.json"))
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    race_date = (payload.get("race_analysis") or {}).get("race_date")
    out = {}
    for number, horse in (payload.get("horses") or {}).items():
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        data = (horse or {}).get("_data") or {}
        ratings = re.split(r"\s*→\s*", str(data.get("rating_trend") or ""))
        ratings = [int(v) if v.isdigit() else None for v in ratings]
        runs = []
        for part in str(data.get("recent_6_detail") or "").split("|"):
            m = re.search(r"第(\d+)仗\((\d{2}/\d{2}/\d{4})[^)]*\):\s*(\S+?)名\s*([^\s]*)", part)
            if not m:
                continue
            i = int(m.group(1)) - 1
            runs.append({"date": m.group(2), "rating": ratings[i] if i < len(ratings) else None,
                         "lbw": "0" if m.group(3) == "1" else m.group(4)})
        out[number] = observations(data.get("current_rating"), race_date, runs)
    return out
