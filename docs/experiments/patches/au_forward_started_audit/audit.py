"""只讀核對：AU 舊 forward arm 有冇收過「快照完成時已經開跑」嘅場次（第九輪 3-forward 第 6 項）。

唔重算判決、唔改樣本、唔寫檔。快照揀法、開跑時間同完成時間全部用正式引擎嗰份。
用法：python3 docs/experiments/patches/au_forward_started_audit/audit.py [--root AU 資料夾] [--since 2026-11-26]
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO), str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts')]
import au_h1_forward as H1  # noqa: E402
import au_hypothesis_forward as F  # noqa: E402


def audit(meetings, core=None):
    from wongchoi_paths import SnapshotArchiveOffline
    core = core or H1._core()
    out = {'with_times': 0, 'no_times': [], 'no_snapshot': 0, 'offline': [], 'early_start': [], 'started': []}
    for meeting in map(Path, meetings):
        try:
            snapshot, created, cutoff = core.select_prerace_snapshot(meeting, 'au')
        except SnapshotArchiveOffline:
            out['offline'].append(meeting.name)
            continue
        if snapshot is None or created is None or created >= cutoff:
            out['no_snapshot'] += 1
            continue
        starts = F.snapshot_start_times(Path(snapshot), meeting)
        if not starts:
            out['no_times'].append(meeting.name)
            continue
        out['with_times'] += 1
        ready = F.snapshot_ready_at(Path(snapshot), created)
        if min(starts.values()) < cutoff:
            out['early_start'].append((meeting.name, min(starts.values()).astimezone(ZoneInfo(F.SYDNEY_TZ)).strftime('%H:%M')))
        late = sorted(n for n, when in starts.items() if ready >= when)
        if late:
            out['started'].append((meeting.name, late))
    return out


def arms():
    """唔查開跑時間嘅現有 arm → 開始日。"""
    return {f'H1（{H1.START_DATE}）': H1.START_DATE,
            **{a.id: a.start for a in F.ARMS.values() if not a.drop_started}}


def main(argv=None):
    from wongchoi_paths import AU_RACING
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=AU_RACING)
    parser.add_argument('--since', default=H1.START_DATE)
    args = parser.parse_args(argv)
    got = audit(H1.meeting_list(args.root, args.since))
    print(f"{datetime.now():%Y-%m-%d %H:%M}｜由 {args.since} 起：有開跑時間 {got['with_times']} 個場次，"
          f"冇開跑時間（核對唔到）{len(got['no_times'])}，冇合格快照 {got['no_snapshot']}，外置碟離線 {len(got['offline'])}")
    print(f"早過 11:30 開跑：{got['early_start'] or '冇'}")
    print(f"快照完成時已開跑（可能污染）：{got['started'] or '冇'}")
    for name, start in arms().items():
        hit = [(m, races) for m, races in got['started'] if m[:10] >= start]
        print(f"  {name}：{sum(len(r) for _, r in hit)} 場 {hit or ''}")
    for label in ('no_times', 'offline'):
        if got[label]:
            print(f"{label}：{got[label]}")


if __name__ == '__main__':
    sys.exit(main())
