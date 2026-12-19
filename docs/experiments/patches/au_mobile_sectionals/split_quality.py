"""Retrospective dev-only mobile split quality; no race results or model scoring."""
import argparse
from collections import Counter
from datetime import date
import gzip
import json
import math
from pathlib import Path
from parse_mobile import SEG


def examine(run):
    """Classify observed cells, retaining no imputed values."""
    c = Counter(rows=1)
    distance = run.get('distance')
    if type(distance) is not int or not 800 <= distance <= 4000:
        c['invalid_distance'] += 1
        return c
    c['distance_not_multiple_200'] += distance % 200 != 0
    c['distance_at_most_1200'] += distance <= 1200
    c['distance_above_1200'] += distance > 1200
    valid = {}
    split, speed = run.get('split') or {}, run.get('kmh') or {}
    for label, (start, end) in SEG.items():
        t, k = split.get(label), speed.get(label)
        if t is None:
            c['blank_' + label] += 1
            continue
        c['observed_' + label] += 1
        if start > distance:
            c['outside_or_partial_' + label] += 1
            continue
        if type(t) not in (float, int) or not math.isfinite(t) or t <= 0:
            c['nonpositive_or_invalid_' + label] += 1
            continue
        if type(k) not in (float, int) or not math.isfinite(k) or k <= 0:
            c['invalid_speed_' + label] += 1
            continue
        if not 30 <= k <= 85 or abs(t - 720 / k) > .07:
            c['time_speed_mismatch_' + label] += 1
            continue
        valid[label] = t
        c['valid_' + label] += 1
        if start == distance:
            c['exact_first_200'] += 1
        if start + end == distance and start != distance and end != 0:
            c['exact_middle_200'] += 1
        if end == 0:
            c['exact_last_200'] += 1
    total = run.get('time')
    if type(total) in (int, float) and math.isfinite(total) and total > 0:
        c['partial_sum_exceeds_total'] += bool(valid and sum(valid.values()) > total + .07)
        expected = [label for label, (start, end) in SEG.items() if start <= distance]
        if distance <= 1200 and distance % 200 == 0 and len(valid) == distance // 200 and all(x in valid for x in expected):
            err = sum(valid.values()) - total
            c['complete_sum_compared'] += 1
            c['complete_sum_within_0_5s'] += abs(err) <= .5
            c['complete_sum_over_0_5s'] += abs(err) > .5
            c['complete_sum_exceeds_total_0_5s'] += err > .5
    vals = [split.get(label) for label in SEG]
    if all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in vals):
        c['all_six_observed'] += 1
        c['all_six_strictly_increasing'] += all(a < b for a, b in zip(vals, vals[1:]))
        c['all_six_strictly_decreasing'] += all(a > b for a, b in zip(vals, vals[1:]))
    return c


def audit(dev, root):
    from ft_rerun_b2 import dev_roster, _norm, venue_key
    roster = dev_roster(Path(dev))
    targets = {k: v for k, v in roster.items() if '2026-11-17' <= k[0] <= '2026-11-23'}
    c = Counter(roster_races=len(targets), roster_runners=sum(map(len, targets.values())))
    for day in sorted({k[0] for k in targets}):
        for path in sorted((Path(root) / day).glob('*.json.gz')):
            with gzip.open(path, 'rt', encoding='utf-8') as f:
                page = json.load(f)
            c['pages_seen'] += 1
            key = (page.get('day'), venue_key(page.get('venue', '')), page.get('race'))
            if key[0] != day or key not in targets:
                c['pages_outside_roster'] += 1
                continue
            c['pages_matched'] += 1
            for horse in page.get('runners', []):
                if _norm(horse.get('name', '')) not in targets[key]:
                    c['runners_outside_roster'] += 1
                    continue
                c['runners_matched'] += 1
                horse_counts = Counter()
                for run in horse.get('runs', []):
                    try:
                        prior = date.fromisoformat(run['date']) < date.fromisoformat(day)
                    except (KeyError, ValueError, TypeError):
                        prior = False
                    if not prior:
                        c['invalid_or_nonprior_rows'] += 1
                        continue
                    observed = examine(run)
                    c.update(observed)
                    horse_counts.update(observed)
                for stage in ('first', 'middle', 'last'):
                    c['runner_with_' + stage] += bool(horse_counts['exact_' + stage + '_200'])
    return dict(sorted(c.items()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dev', required=True)
    p.add_argument('--mobile-root', required=True)
    a = p.parse_args()
    print(json.dumps(audit(a.dev, a.mobile_root), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
