"""Local, outcome-blind quote inventory. The same lock feeds power and adjudication."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent),
    str(HERE.parents[3] / ".agents/skills/nba/nba_daily_auto"),
    str(HERE.parents[3] / ".agents/skills/nba"),
]
from nba_tipoff_20270101.build import NY, SYD, opp
from nba_absence_share_20261231 import judge as ref
from nba_absence_share_20261231.profit_run import STAT
from nba_identity import availability_name_key
from nba_schedule import canonical_game_tag
from nba_market_ledger import _aware, devig_two_way_proportional

BUFFER = timedelta(minutes=10)


def us_day(day):
    us = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    if not ref.dev_day(day) or not opp.us_day_ok(us):
        raise ValueError(f"outside dev window: {day}")
    return us


def release(us):
    return datetime.combine(date.fromisoformat(us), time(17), NY)


def lock_day(day, rows):
    us = us_day(day)
    published = release(us)
    groups = defaultdict(dict)
    snaps, tips, counts = {}, {}, Counter()
    for r in rows:
        kind = r.get("row_type")
        production = kind == "model_obs" and r.get("snapshot_role") == "production"
        price = kind == "price_obs" and r.get("price_source") == "ou_two_way" and r.get("side") == "over"
        if not (price or production):
            continue
        if r.get("target_date") != day:
            raise ValueError("target date and ledger disagree")
        tag = canonical_game_tag(r["game_tag"])
        tip = _aware(r.get("tip_off"))
        if any(r.get(k) is not False for k in ("post_tip", "tip_unknown", "late_write")):
            counts["flagged_obs"] += int(price)
            continue
        if not tip or tip.astimezone(NY).date().isoformat() != us or tip.astimezone(SYD).date().isoformat() != day:
            counts["unknown_or_other_day_tip_obs"] += int(price)
            continue
        if tips.setdefault(tag, tip) != tip:
            raise ValueError(f"conflicting tip {day} {tag}")
        written = _aware(r.get("recorded_at"))
        if production:
            created, cap = _aware(r.get("snapshot_created_at")), _aware(r.get("odds_captured_at"))
            if created and cap and written and cap <= created < tip and written < tip:
                syd = created.astimezone(SYD)
                if syd.date().isoformat() == us and syd.hour == 21:
                    snaps[tag] = min(snaps.get(tag, (created, cap)), (created, cap))
            continue
        if r.get("capture_source") != "extraction_time":
            counts["unverified_capture_obs"] += 1
            continue
        cap = _aware(r.get("captured_at"))
        s = STAT.get(r.get("market"))
        if not s:
            counts["other_stat_obs"] += 1
            continue
        try:
            line, over, under = (float(r[k]) for k in ("ou_line", "price", "complement_price"))
        except (TypeError, KeyError, ValueError):
            counts["incomplete_quote_obs"] += 1
            continue
        if not (line > 0 and line % 1 == 0.5 and min(over, under) > 1 and all(map(math.isfinite, (over, under)))):
            counts["invalid_quote_obs"] += 1
            continue
        name = availability_name_key(r["player"])
        if not name:
            raise ValueError("empty player identity")
        k = (tag, name, s, line)
        timeline = groups[k]
        if not cap or not written or not cap <= written < tip:
            counts["invalid_clock_obs"] += 1
            continue
        if timeline.setdefault(cap, (over, under)) != (over, under):
            raise ValueError(f"conflicting price at the same capture: {day} {k}")
    # EXP-12/31 locks one quote snapshot per game. A withdrawn older line cannot
    # reappear in the 21:00 comparison just because it once had a price.
    at_snapshot = {}
    for (tag, _, _, _), timeline in groups.items():
        if tag in snaps:
            at = max((x for x in timeline if x <= snaps[tag][1]), default=None)
            if at and (tag not in at_snapshot or at > at_snapshot[tag]):
                at_snapshot[tag] = at
    locked = []
    for (tag, name, stat, line), timeline in sorted(groups.items()):
        eligible = [t for t in timeline if t >= published + BUFFER]
        if not eligible:
            why = "tip_before_cutoff" if tips[tag] <= published + BUFFER else "no_post_report_quote"
            counts[why] += 1
            continue
        t = min(eligible)
        pre = max((x for x in timeline if x < published), default=None)
        at21 = at_snapshot.get(tag)
        if at21 not in timeline:
            at21 = None

        def pair(at):
            return [at.isoformat(), *timeline[at]] if at else None

        locked.append(
            dict(
                day=day,
                us=us,
                game=tag,
                name=name,
                stat=stat,
                line=line,
                cap=t.isoformat(),
                tip=tips[tag].isoformat(),
                over=timeline[t][0],
                under=timeline[t][1],
                before=pair(pre),
                snapshot21=pair(at21),
            )
        )
    return locked, counts


def inventory(folder):
    out, counts, sources = [], Counter(), {}
    select = re.compile(rb'"row_type"\s*:\s*"(price_obs|model_obs)"')
    for name, path in sorted(ref.ledger_dev_files(folder).items()):
        d = name[:-6]
        if not opp.us_day_ok((date.fromisoformat(d) - timedelta(days=1)).isoformat()):
            continue
        start_sha = ref.file_sha(path)
        with open(path, "rb") as f:

            def selected():
                for line in f:
                    if (b'"ou_two_way"' in line or b'"production"' in line) and select.search(line):
                        yield json.loads(line)

            rows, reasons = lock_day(d, selected())
        out.extend(rows)
        counts.update(reasons)
        if ref.file_sha(path) != start_sha:
            raise ValueError(f"ledger changed during inventory: {d}")
        sources[d] = dict(path=str(Path(path).resolve()), sha=start_sha)
    return out, dict(counts), sources
