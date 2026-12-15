#!/bin/bash
# Run from the repository root, after creating and verifying the dev pack.
# colab_job performs its own date scan, input SHA verification and shutdown.
set -euo pipefail
PACK='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-stat-sweep-dev-v2'
OUT='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-stat-sweep-results-v3'
mount | grep -Fq 'on /Volumes/Kelvin Hardisk 1 ' || { echo 'external disk is not mounted' >&2; exit 1; }
mkdir -p "$OUT"
python3 .agents/scripts/colab_job.py run \
  --script .agents/skills/nba/research/stat_sweep_colab.py \
  --input .agents/skills/nba/research/stat_sweep.py \
  --input .agents/skills/nba/research/stat_sweep_public.py \
  --repo-bundle .agents/skills/nba/research/colab_boxscore_context.py \
  --repo-bundle .agents/skills/nba/nba_engine/model.py \
  --repo-bundle .agents/skills/nba/nba_engine/config.json \
  --repo-bundle .agents/skills/nba/nba_schedule.py --allow-dirty \
  --input "$PACK/dev_legs.jsonl" \
  --input "$PACK/dev_box.csv" \
  --input "$PACK/pack_manifest.json" \
  --holdout-after 2026-12-07 \
  --holdout-dates 2026-10-29,2026-11-01,2026-11-02,2026-11-03 \
  --gpu none --timeout 14400 \
  --title 'NBA two-layer dev stat sweep, CPU' \
  --output "/content/stat_sweep_output/ranking.csv:$OUT/ranking.csv" \
  --output "/content/stat_sweep_output/asof_audit.json:$OUT/asof_audit.json" \
  --output "/content/stat_sweep_output/summary.json:$OUT/summary.json" \
  --output "/content/stat_sweep_output/public_ranking.csv:$OUT/public_ranking.csv" \
  --output "/content/stat_sweep_output/public_summary.json:$OUT/public_summary.json" \
  "$@"
