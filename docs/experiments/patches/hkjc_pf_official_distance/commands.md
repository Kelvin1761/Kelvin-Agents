# EXP-20261203-02 dev

Candidate HEAD: d6a60ea6902c74e53176818348bbb6645df7d075
Baseline origin/main: 0846dc6d9c99f164ede393269de5b56200305ec1
Disk: `df -h "/Volumes/Kelvin Hardisk 1"` (732 GiB available).
Environment: `export TMPDIR="$PWD/.scratch/tmp" PYTHONDONTWRITEBYTECODE=1; export PATH="/usr/bin:$PATH"`
Attempted `git worktree add --detach .scratch/base 0846dc6d9c99f164ede393269de5b56200305ec1`: denied because shared Git metadata is outside writable sandbox.
Fallback: `git clone --no-hardlinks --no-checkout --local . .scratch/baseline-repo` then `git -C .scratch/baseline-repo worktree add --detach ../base 0846dc6d9c99f164ede393269de5b56200305ec1`.

Candidate:
`python3 .agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_replay_eval.py run --meeting-root "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all" --since 2020-09-01 --until 2024-07-31 --dump-matrix --out "$PWD/.scratch/gate/cand.jsonl" > .scratch/gate/cand.log 2>&1`

Baseline:
`python3 .scratch/base/.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_replay_eval.py run --meeting-root "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all" --since 2020-09-01 --until 2024-07-31 --dump-matrix --out "$PWD/.scratch/gate/base.jsonl" > .scratch/gate/base.log 2>&1`

First baseline attempt failed: no data-root markers in isolated worktree. `cp .wongchoi_data_root .wongchoi_au_data_root .wongchoi_hk_data_root .scratch/base/`; repeated baseline command above unchanged.
