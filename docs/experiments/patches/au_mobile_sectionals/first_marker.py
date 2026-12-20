"""EXP-20261220-115. Event-balanced reliability of a start-to-marker comparison."""
from collections import Counter, defaultdict
from itertools import combinations
import math
from statistics import mean

from leading_window import TAILS, leading


def credit(x, y):
    if not math.isfinite(x) or not math.isfinite(y):
        raise ValueError("nonfinite time")
    a, b = round(x, 6), round(y, 6)
    return .5 if a == 0 or b == 0 else float((a > 0) == (b > 0))


def scores(entries):
    if (len(entries) < 2 or len({q[:2] for q in entries}) != 1
            or any(len(q) != 5 or any(not math.isfinite(v) or v <= 0 for v in q) for q in entries)):
        raise ValueError("need two horses with same geometry")
    comparisons = []
    for a, b in combinations(entries, 2):
        mobile, official, first = (a[i]-b[i] for i in (2, 3, 4))
        comparisons.append((credit(mobile, official), credit(mobile, first), credit(official, first)))
    return tuple(mean(row) for row in zip(*comparisons))


class First:
    def __init__(self):
        self.events = defaultdict(lambda: defaultdict(dict))
        self.seen = set()

    def observe(self, day, venue, number, code, row, parts):
        event = day, venue, number
        if (event, code) in self.seen:
            raise ValueError("duplicate race entry")
        self.seen.add((event, code))
        for k in TAILS:
            status, values = leading(row, parts, k)
            if status == "compared":
                edge, est, got = values
                self.events[event][k][code] = (parts[0]['length_m'], edge, est, got, parts[0]['seconds'])

    def compute(self):
        by_day, by_track = defaultdict(list), defaultdict(list)
        by_length = defaultdict(lambda: defaultdict(list))
        by_group = defaultdict(list)
        counts = Counter()
        for (day, venue, _), windows in sorted(self.events.items()):
            event = []
            for k in TAILS:
                rows = list(windows[k].values())
                if len(rows) < 2:
                    event.extend((0, 0., 0., 0.))
                    continue
                s = scores(rows)
                counts[k] += len(rows)
                by_length[k][int(rows[0][0])].append(s[1])
                by_group[k].append((venue, s[1]))
                event.extend((1, *s))
            if sum(event[::4]):
                by_day[day].append(event)
                by_track[venue].append(event)
        if any(not by_group[k] for k in TAILS):
            raise ValueError("no comparisons available")
        detail = {}
        for k in TAILS:
            most = Counter(place for place, _ in by_group[k])
            excluded = min(most, key=lambda v: (-most[v], v))
            remaining = [value for venue, value in by_group[k] if venue != excluded]
            detail[k] = {
                "races": len(by_group[k]), "courses": len(most), "runners": counts[k],
                "max_course_count": most[excluded],
                "minus_top_course": mean(remaining) if remaining else None,
                "lengths": {q: (len(values), mean(values)) for q, values in by_length[k].items()},
            }
        out = []
        for groups in (by_day, by_track):
            points = [list(map(sum, zip(*block))) for block in groups.values()]
            out.append(sorted(points))
        return detail, out
