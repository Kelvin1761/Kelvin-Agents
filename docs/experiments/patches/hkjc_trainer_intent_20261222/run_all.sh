#!/bin/bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
PATCH="$ROOT/docs/experiments/patches/hkjc_trainer_intent_20261222"
BASE='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222/v2/base.jsonl'
WORK='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-trainer-intent-20261222'
DATA='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/work/data'
mount | grep -Fq 'on /Volumes/Kelvin Hardisk 1 ' || { echo 'External disk not mounted' >&2; exit 1; }
mkdir -p "$WORK/tmp" "$WORK/results"
export TMPDIR="$WORK/tmp"
[ -f "$BASE" ] || { echo 'Registered baseline not yet available' >&2; exit 1; }
DB='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222/topdb'
cd "$ROOT"
python3 "$PATCH/features.py" "$BASE" "$DATA" "$WORK/features.jsonl" "$DB"
python3 "$PATCH/model.py" "$BASE" "$WORK/features.jsonl" "$WORK/results"
for arm in T1 T2; do
  python3 .agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py "$BASE" "$WORK/results/$arm.jsonl" --window dev > "$WORK/results/${arm}_v52.txt"
done
python3 "$PATCH/evaluate.py" "$BASE" "$WORK/results" "$DATA/pit_rows_dev.csv.gz"
shasum -a 256 "$BASE" "$WORK/features.jsonl" "$DATA/pit_rows_dev.csv.gz" > "$WORK/results/inputs.sha256"
echo "Outputs: $WORK/results"
