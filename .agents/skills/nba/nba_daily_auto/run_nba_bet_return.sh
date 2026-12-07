#!/bin/bash
set -eu
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
cd "$REPO_ROOT"
NOTIFY_ENV="${WC_NOTIFY_ENV_FILE:-$HOME/.wongchoi_notify.env}"
[ ! -f "$NOTIFY_ENV" ] || source "$NOTIFY_ENV"
export WONGCHOI_NBA_DATA_ROOT="${WONGCHOI_NBA_DATA_ROOT:-$HOME/WongChoiData/Wong Choi NBA Analysis}"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/caffeinate -ims /usr/bin/python3 "$SCRIPT_DIR/nba_bet_return_job.py" "$@"
