#!/bin/bash
set -eu
cd "$(dirname "$0")/../../../.."
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 docs/experiments/patches/hkjc_rating_manage/coverage.py
boot="${1:-2000}"
for arm in g h i j; do
  python3 docs/experiments/patches/hkjc_rating_manage/analyze.py --arm "$arm" --boot "$boot" > "docs/experiments/patches/hkjc_rating_manage/out/$arm-imputed-$boot.json"
done
