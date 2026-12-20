"""Retrospective dev-only mobile split quality; no race results or model scoring."""
import argparse
from collections import Counter
from datetime import date
import gzip
import json
from pathlib import Path
from parse_mobile import SEG  # loads the shared sectional definition
from au_sectional_split_quality import examine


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
