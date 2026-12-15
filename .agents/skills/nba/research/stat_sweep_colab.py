#!/usr/bin/env python3
"""Colab entry: fetch public historical seasons, then evaluate both packed dev layers."""
from pathlib import Path
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
import json
from types import SimpleNamespace
import sys
import pandas as pd
sys.path[:0] = ['/content', '/content/repo/.agents/skills/nba/research', '/content/repo/.agents/skills/nba']
import colab_boxscore_context as espn
import stat_sweep
import stat_sweep_public

out = Path('/content/stat_sweep_output')
stat_sweep.analyze(SimpleNamespace(input_dir=Path('/content'), output_dir=out, bootstrap=999, seed=42))
# Only fetch the two older seasons. The filtered local pack provides 2025-26 and
# current season, preventing any access to the four forbidden current-season days.
rc = espn.main(['--seasons', '2023-24,2024-25', '--as-of', '2026-12-07', '--output-dir', '/content/espn_historical'])
if rc:
    raise RuntimeError('historical ESPN fetch failed')
fetch = json.loads(Path('/content/espn_historical/boxscore_context_summary.json').read_text())['fetch_stats']
if any(fetch.get(k, 0) for k in ('scoreboard_errors', 'summary_errors', 'summary_skipped')):
    raise RuntimeError('historical ESPN fetch incomplete: ' + str(fetch))
hist = pd.read_parquet('/content/espn_historical/boxscore_context.parquet')
if set(hist.season) != {'2023-24', '2024-25'}:
    raise RuntimeError('missing historical ESPN season')
recent = pd.read_csv('/content/dev_box.csv', dtype={'event_id': str, 'player_id': str})
hist = hist[hist.season.isin(['2023-24', '2024-25'])][stat_sweep.BOX_FIELDS]
box = pd.concat([hist, recent], ignore_index=True)
stat_sweep_public.run(box, out)
