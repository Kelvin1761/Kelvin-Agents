"""EXP-20261220-113. Verify lead-in windows against recorded splits, without scoring."""
from collections import Counter, defaultdict
from itertools import combinations
import math

from mobile_official_clock import differences
from sectional_pit import segments

TAILS = (400, 600, 800, 1000)


def leading(run, parts, tail):
    """Complete trailing cells and matching physical boundaries required on both sides."""
    if type(tail) is not int or tail not in TAILS:
        raise ValueError("untested boundary")
    d, t = run['distance'], run['time']
    if (type(d) is not int or type(t) not in (int, float) or not math.isfinite(t) or t <= 0
            or not parts or parts[-1]['end_m'] != d or parts[0]['start_m'] != 0
            or any(a['end_m'] != b['start_m'] for a, b in zip(parts, parts[1:]))
            or any(p['start_m'] >= p['end_m'] or p['seconds'] <= 0
                   or not math.isfinite(p['seconds']) for p in parts)):
        raise ValueError("invalid prior")
    if d <= tail:
        return 'outside', None
    edge = d-tail
    valid = segments(run)
    times = {bounds: run['split'][label] for label, bounds in valid.items()}
    needed = [(n, n-200) for n in range(tail, 0, -200)]
    if not all(key in times for key in needed):
        return "missing_mobile", None
    estimate = t - sum(times[key] for key in needed)
    if not 0 < estimate < t:
        return "nonpositive", None
    if not any(p['end_m'] == edge for p in parts):
        return 'no_official_boundary', None
    measured = sum(p['seconds'] for p in parts if p['end_m'] <= edge)
    return "compared", (edge, estimate, measured)


class Observation:
    def __init__(self):
        self.values = {k: defaultdict(dict) for k in TAILS}
        self.counts = {k: Counter() for k in TAILS}
        self.seen = set()

    def add(self, row, run, parts):
        event = row['day'], row['race'], row['archive_sha'], row['distance']
        code = row['code']
        if (not code or not row['archive_sha'] or run['distance'] != row['distance']
                or row['day'] != run['date'] or (event, code) in self.seen):
            raise ValueError("unverified event")
        self.seen.add((event, code))
        for k in TAILS:
            status, value = leading(run, parts, k)
            self.counts[k][status] += 1
            if value is not None:
                self.values[k][event][code] = value

    def report(self):
        output = {}
        for k in TAILS:
            counts = self.counts[k]
            if sum(counts.values()) != len(self.seen):
                raise ValueError("missing observation")
            pairs, lengths, delta = Counter(), Counter(), []
            for field in self.values[k].values():
                for metres, estimated, measured in field.values():
                    lengths[metres] += 1
                    delta.append(estimated-measured)
                for left, right in combinations(field.values(), 2):
                    if left[0] != right[0]:
                        raise ValueError("different start distance")
                    a = round(left[1]-right[1], 6)
                    b = round(left[2]-right[2], 6)
                    pairs["tie" if not a or not b else "agree" if (a > 0) == (b > 0) else "opposite"] += 1
            output[k] = {"counts": dict(counts), "lengths": dict(lengths),
                         "pairs": dict(pairs), "distinct_races": len(self.values[k]),
                         "bias": round(sum(delta)/len(delta), 5) if delta else None,
                         "errors": differences(delta)}
        return output
