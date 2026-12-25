#!/bin/bash
# 逐季跑 pbp.py，已有輸出就跳過；一次兩季
R="/Volumes/Kelvin Hardisk 1/WongChoi-Archive"; P="$R/scratch/nba-pbp-20261225"
export PYTHONDONTWRITEBYTECODE=1
run(){ [ -s "$P/agg/agg.$1.parquet" ] || "$R/scratch/nba-model-20261224/venv/bin/python" "$P/code/pbp.py" "$R/research/nba-hoopr-20261224" "$P/agg" "$1"; echo "done $1 $?"; }
export -f run; export R P
printf '%s\n' $(seq 2026 -1 2007) | xargs -P 2 -I{} bash -c 'run {}'
