#!/usr/bin/env python3
"""Descriptive dev dump only; equality to 60 is not evidence of missingness."""
import json, sys
from collections import Counter
from pathlib import Path
p = json.loads(Path(sys.argv[1]).read_text())['races']
c = Counter()
for race in p:
    for row in race['rows']:
        runs = row.get('pf_runs')
        c['runners'] += 1
        c['pf_runs_recorded'] += bool(runs)
        c['pf_score_60'] += row.get('features', {}).get('pace_figure_score') == 60
        c['sectional_score_60'] += row.get('features', {}).get('sectional_score') == 60
        c['placed'] += row['pos'] <= 3
print('races', len(p), 'dates', len({r['date'] for r in p}), dict(c))
