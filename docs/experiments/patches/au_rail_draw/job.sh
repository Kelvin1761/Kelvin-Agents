#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
PACK='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-rail-draw-dev'
RESULT='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-rail-draw-results'
mkdir -p "$RESULT"
cd "$ROOT"
exec python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/au_rail_draw/colab_job.py \
  --allow-dirty --input "$PACK/dev.json" --holdout-after 2026-11-23 --gpu none --timeout 3600 \
  --repo-bundle .agents/skills/au_racing/au_wong_choi_auto/scripts/au_logloss_ruler.py \
  --repo-bundle .agents/skills/shared_racing/eval_metrics.py \
  --output "/content/au_rail_draw_results.json:$RESULT/results.json" \
  --title 'AU frozen dev draw research through 2026-11-23' "$@"
