#!/usr/bin/env python3
"""澳洲混合排名（D11）逐場用量（I436／I407）。唯讀：只讀場次資料夾、封存快照同排程 run log，唔寫任何檔。

每場兩樣嘢：
1. 用咗未：資料夾入面有冇有效收據（`blend_receipt.check`，即係 dashboard 用嗰份）；冇就寫退返純引擎嘅原因
   （排程 `model-blend` 最後一次記錄，`au_run_summary.blend_outcomes`；收據失效就寫失效原因）。
2. 撤回監察點處理：照 `au_model_blend_forward.collect` 原有規則（晚更全場賽前快照）分類，
   分開「得逐場快照／封得遲／冇快照」同刻意剔走嘅場次。**只係列出嚟，正式評估基準一個字都唔改。**

    python3 au_blend_usage.py [--since 2026-12-27] [--until YYYY-MM-DD] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import au_model_blend_forward as F  # noqa: E402 — 共用 sys.path 同 blend_receipt（唔用佢嘅判決）

START = "2026-12-27"
NO_REQUEST = "no_request"
FORWARD_TEXT = {
    "valid_receipt": "全場快照有有效混合收據（未核對賽果）", "engine_only": "全場快照冇收據（純引擎，唔計）", "invalid": "全場快照收據無效（唔計）",
    "not_in_snapshot": "全場快照冇呢場", "no_cutoff": "缺開跑截止時間", "offline": "快照喺外置碟（未掛載）",
    "corpus_excluded": "刻意剔走（語料剔除）",
}
RECEIPT_TEXT = {"stale_engine": "重評後收據失效", "runners": "出賽馬有變，收據失效", "frozen": "凍結權重已換"}


def fallback_text(code: str) -> str:
    from au_run_summary import BLEND_REASONS
    if code == NO_REQUEST:
        return "排程冇要求混合（少過四匹、已開跑或者開關未開）"
    return BLEND_REASONS.get(code) or RECEIPT_TEXT.get(code) or f"收據無效（{code}）"


def runlog_outcomes(log_dir: Path, since: str) -> dict:
    """{(場次, 場號): None｜原因}：全部 run 按開始時間排，每場取最後一次記錄。"""
    from au_run_summary import blend_outcomes
    steps = []
    first = (date.fromisoformat(since) - timedelta(days=1)).strftime("%Y%m%d")   # 前一晚晚更已經會寫收據
    for path in sorted(Path(log_dir).glob("run-*.json"), key=lambda p: p.stem.rsplit("-", 1)[-1]):
        if path.stem.rsplit("-", 1)[-1][:8] < first:
            continue
        try:
            steps += [s for s in json.loads(path.read_text(encoding="utf-8")).get("steps") or []
                      if s.get("step") == "model-blend" and str(s.get("meeting", ""))[:10] >= since
                      and isinstance(s.get("wanted"), list) and isinstance(s.get("used"), list)]
        except (OSError, ValueError, AttributeError):
            continue
    try:
        return blend_outcomes(steps)
    except (KeyError, TypeError):
        return {}


def forward_class(meeting: Path, core, corpus_excluded: dict) -> tuple[str, Path | None, str]:
    """→ (分類碼, 合資格快照, 補充)。同 `F.collect` 一樣揀快照；唔合資格就用覆盤嘅 `snapshot_reason` 講原因。"""
    from live_record_exclusions import exclusion
    import post_review
    from wongchoi_paths import SnapshotArchiveOffline

    if meeting.name in corpus_excluded:
        entry = corpus_excluded[meeting.name]
        return "corpus_excluded", None, str(entry.get("detail") or entry.get("reason") or "")
    if (entry := exclusion("au", meeting)) is not None:
        return "excluded", None, str(entry.get("detail") or entry.get("reason") or "")
    try:
        snapshot, created, cutoff = core.select_prerace_snapshot(meeting, "au", required_glob="Race_*_Logic.json")
        if cutoff is None:
            return "no_cutoff", None, ""
        if snapshot and created and created < cutoff:
            return "valid_receipt", Path(snapshot), ""
        why = post_review.snapshot_reason(meeting, core, cutoff)
    except SnapshotArchiveOffline:
        return "offline", None, ""
    except Exception as exc:  # noqa: BLE001 — 壞快照照列原因，唔令成份統計死
        return "snapshot_unusable", None, f"{type(exc).__name__}: {str(exc)[:80]}"
    return why["reason"], None, why.get("earliest_snapshot", "")


def _text(code: str, extra: str) -> str:
    import post_review
    if code in FORWARD_TEXT:
        return FORWARD_TEXT[code] + (f"（{extra}）" if extra and code == "corpus_excluded" else "")
    row = {"reason": code, "reason_text": ""}
    if code == "late_snapshot":
        row["earliest_snapshot"] = extra or "時間未知"
    if code == "excluded":
        row["exclusion_reason"] = extra
    return post_review.reason_text(row)


def collect(root, since: str = START, until: str | None = None, *, log_dir: Path | None = None) -> list[dict]:
    from corpus_exclusions import load_exclusions
    from corpus_paths import meeting_dirs
    import unified_reflector_core as core

    outcomes = runlog_outcomes(log_dir or HERE / "logs", since)
    kept = {m.name for m in meeting_dirs(Path(root))}
    corpus_excluded = {name: entry for name, entry in load_exclusions("au").items() if name not in kept}
    rows = []
    for meeting in sorted(meeting_dirs(Path(root), include_excluded=True), key=lambda p: p.name):
        day = meeting.name[:10]
        if day < since or (until and day > until):
            continue
        code, snapshot, extra = forward_class(meeting, core, corpus_excluded)
        for path in sorted(meeting.glob("Race_*_Logic.json"), key=lambda p: int(p.name.split("_")[1])):
            race = int(path.name.split("_")[1])
            official, reason = F.blend_receipt.check(meeting, race, meeting=meeting.name)
            if official is None and reason == "missing":
                reason = outcomes.get((meeting.name, race)) or NO_REQUEST
            forward = code
            if snapshot is not None:
                if not (snapshot / path.name).exists():
                    forward = "not_in_snapshot"
                else:
                    sealed, why = F.blend_receipt.check(snapshot, race, meeting=meeting.name)
                    forward = "valid_receipt" if sealed else "engine_only" if why == "missing" else "invalid"
            rows.append({"date": day, "meeting": meeting.name, "race": race, "used": official is not None,
                         "fallback": None if official else fallback_text(reason),
                         "forward": forward, "forward_text": _text(forward, extra)})
    return rows


def summarise(rows: list[dict]) -> dict:
    used = sum(r["used"] for r in rows)
    return {"races": len(rows), "used": used, "engine_only": len(rows) - used,
            "fallback": dict(Counter(r["fallback"] for r in rows if not r["used"]).most_common()),
            "forward": dict(Counter(r["forward_text"] for r in rows).most_common()),
            "days": sorted({r["date"] for r in rows})}


def review_block(root, day: str, *, since: str = START, log_dir: Path | None = None) -> dict | None:
    """覆盤用：當日同 `since` 起累計。`day` 早過開始日 = None（唔顯示）。"""
    if day < since:
        return None
    rows = collect(root, since, day, log_dir=log_dir)
    return {"since": since, "today": summarise([r for r in rows if r["date"] == day]), "total": summarise(rows),
            "note": "用咗 = 場次資料夾有有效收據（同 dashboard 一樣）；快照分類未核對賽果，唔代表已計入撤回監察；正式基準不變。"}


def render_md(block: dict, day: str) -> list[str]:
    def line(label, s):
        bits = [f"{label}：{s['races']} 場，用到混合 {s['used']}，退返純引擎 {s['engine_only']}"]
        if s["fallback"]:
            bits.append("原因：" + "、".join(f"{k} {v}" for k, v in s["fallback"].items()))
        return "；".join(bits)
    out = ["## 混合排名用量（試上線・forward 監察中）", "",
           f"- {line(day, block['today'])}", f"- {line(block['since'] + ' 起累計', block['total'])}"]
    if block["total"]["forward"]:
        out.append("- 賽前快照分類（累計）：" + "、".join(f"{k} {v}" for k, v in block["total"]["forward"].items()))
    return out + ["", block["note"], ""]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", default=START)
    ap.add_argument("--until")
    ap.add_argument("--data-root")
    ap.add_argument("--log-dir")
    ap.add_argument("--json", action="store_true", help="逐場明細")
    a = ap.parse_args(argv)
    from wongchoi_paths import AU_RACING
    rows = collect(a.data_root or AU_RACING, a.since, a.until, log_dir=Path(a.log_dir) if a.log_dir else None)
    print(json.dumps(rows if a.json else summarise(rows), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
