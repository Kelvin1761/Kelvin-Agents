#!/usr/bin/env python3
"""D32（Kelvin 2027-01-01）：ROI 板 `nba_featured` 全部歷史照正式口徑（開賽前收盤照計）重寫。

正常 postgame（`nba_daily_schedule._bet_tracking`）本身每次都用 `record_days` 成段歷史重寫，
所以下一次有賽果嘅 postgame 會自動更正。呢個步驟係唔想等嗰次、或者要先睇清楚改咗邊幾日時用：
同 postgame 一模一樣嘅來源、檢查同寫入（`export_tracking(..., settle_withdrawn=True)` →
`require_featured_availability` → `require_board_coverage` → `tracking_days` → `record_days`），
板上唔見咗任何一日會照 `record_days` 拒寫。可重複執行；已經一致就乜都唔寫。

  python3 .agents/skills/nba/nba_daily_auto/nba_featured_roi_rebuild.py           # 預演（預設，唔寫）
  python3 .agents/skills/nba/nba_daily_auto/nba_featured_roi_rebuild.py --apply   # 真係寫入 roi_board.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
for path in (HERE, HERE.parent, REPO, REPO / "Horse_Racing_Dashboard" / "backend",
             REPO / ".agents" / "skills" / "shared_racing" / "scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import nba_combo_roi  # noqa: E402
import wongchoi_roi as board  # noqa: E402

FEATURED_START_DATE = "2026-11-11"   # 同 nba_daily_schedule.FEATURED_START_DATE


def plan(tracking: dict, entry: dict | None) -> tuple[dict, dict]:
    """(新每日數, {日: (舊, 新)} 有分別嘅日子)。"""
    days = board._days(nba_combo_roi.tracking_days({"records": tracking.get("featured_records") or []}))
    cutoff = entry["day"]
    days = {d: row for d, row in days.items() if d <= cutoff}
    old = (entry or {}).get("days") or {}
    changed = {d: (old.get(d), days.get(d)) for d in sorted(set(old) | set(days)) if old.get(d) != days.get(d)}
    return days, changed


def main(argv=None, *, exporter=None, path: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="寫入 ROI 板（預設只預演）")
    args = ap.parse_args(argv)
    if exporter is None:
        from services.nba_tracking import export_tracking
        exporter = lambda: export_tracking(REPO, cards_only=True, official_featured=True, settle_withdrawn=True)  # noqa: E731
    entry = board.load_board(path)["domains"].get("nba_featured")
    if not entry or "days" not in entry:
        print("ROI 板冇 nba_featured 每日歷史，唔處理")
        return 1
    tracking = exporter()
    nba_combo_roi.require_featured_availability(tracking)
    nba_combo_roi.require_board_coverage(tracking, entry["day"], cutoff=entry["day"])
    cutoff = entry["day"]
    if any(d > cutoff for d in entry["days"]):
        raise ValueError("NBA featured history exceeds board cutoff")
    if any(str(w).startswith("publication_read_warning:") and str(w).split(":", 2)[1] <= cutoff
           for w in tracking.get("warnings") or []):
        raise OSError("NBA publication history unavailable")
    featured_days = {r.get("day") for r in tracking.get("featured_records") or []}
    if any(str(w).startswith("settlement_file_missing:")
           and FEATURED_START_DATE <= str(w).split(":", 1)[1] <= cutoff
           and str(w).split(":", 1)[1] in featured_days for w in tracking.get("warnings") or []):
        raise OSError("NBA featured settlement history missing")
    pending = sorted(str(r.get("id")) for r in tracking.get("featured_records") or []
                     if r.get("state") == "pending" and FEATURED_START_DATE <= str(r.get("day")) <= cutoff)
    if pending:      # 賽果分批入帳：新增嘅收盤注可以抵銷漏計嘅舊注，淨係比注數捉唔到
        raise ValueError(f"NBA featured history has unsettled bets: {pending}")
    days, changed = plan(tracking, entry)
    if any(d in days and days[d]["bets"] < row["bets"] for d, row in entry["days"].items()):
        raise ValueError("NBA featured history would lose settled bets")
    old_total = board.add_rows(v for d, v in entry["days"].items() if FEATURED_START_DATE <= d <= entry["day"])
    new_total = board.add_rows(v for d, v in days.items() if FEATURED_START_DATE <= d <= entry["day"])
    for day, (before, after) in changed.items():
        print(f"{day}：{before} → {after}")
    print(f"累計：{old_total} → {new_total}；改 {len(changed)} 日")
    if not changed:
        print("已經一致，唔使寫")
        return 0
    if not args.apply:
        print("預演：未寫入。確認後加 --apply")
        return 0
    board.record_days("nba_featured", days, day=entry["day"], since=FEATURED_START_DATE, path=path)
    print("已寫入 nba_featured")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
