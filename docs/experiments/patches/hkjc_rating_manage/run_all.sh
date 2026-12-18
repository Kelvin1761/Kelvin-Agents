#!/bin/bash
set -eu
cd "$(dirname "$0")/../../../.."
# Do not launch an incomplete six-arm run when the race bands are unavailable.
python3 - <<'PYCODE'
import json
from pathlib import Path
p = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-rating-manage-20261218-features.jsonl')
with p.open() as f:
    if not any(json.loads(line)['arms']['c'] is not None for line in f):
        raise SystemExit('c unavailable: actual race rating bands must be supplied first')
PYCODE
mkdir -p docs/experiments/patches/hkjc_rating_manage/out
for arm in a b c d e f; do
  OPENBLAS_NUM_THREADS=1 python3 docs/experiments/patches/hkjc_rating_manage/analyze.py --arm "$arm" --boot 2000 > "docs/experiments/patches/hkjc_rating_manage/out/$arm.json"
done
