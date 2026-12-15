#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../../.."
scratch='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch'
python3 -c 'import os,sys; sys.exit(0 if os.path.ismount("/Volumes/Kelvin Hardisk 1") else 1)' || {
  echo 'External archive is not mounted; refusing to write locally' >&2
  exit 1
}
mkdir -p "$scratch/hkjc-rail-draw-results/v2"
exec python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/hkjc_rail_draw/analyze.py \
  --input-dir "$scratch/hkjc-rail-draw-dev" \
  --output "/content/rail-draw-results.json:$scratch/hkjc-rail-draw-results/v2/results.json" \
  --output "/content/rail-draw-cells.csv:$scratch/hkjc-rail-draw-results/v2/cells.csv" \
  --holdout-after 2024-07-31 --gpu none --timeout 3600 \
  --title 'HKJC rail draw dev exploratory ds_SD baseline' "$@"
