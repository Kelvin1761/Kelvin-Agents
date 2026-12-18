#!/bin/zsh
set -eu

# Location-independent: works from the local repo (post 2026-07-14 migration)
# and from any other checkout — the project dir is wherever this script lives.
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO_ROOT="$(cd "$PROJECT_DIR/.." && pwd)"
CONTROL_PLANE="$REPO_ROOT/.agents/skills/shared_wong_choi/control_plane.py"
cd "$PROJECT_DIR"

# 追上 origin/main。⚠️ 五個排程共用同一個 worktree，而 2026-09-09 之前**只有 AU
# 個 wrapper 會 ff** —— 其餘四個更新 code 全靠 AU 啱啱好有開工帶挈。AU 一停，
# 佢哋就無限期跑舊 code 而冇任何嘢會投訴。失敗唔會阻開工（見個 script 頭）。
/usr/bin/python3 "$REPO_ROOT/.agents/scripts/wongchoi_self_update.py" "$REPO_ROOT" || true

# Backward compatible with the external launcher: historically it passed only
# --refresh-today for the 09:00 card and no positional mode for the 18:00 run.
MODE="daily"
if [ "${1:-}" = "card" ] || [ "${1:-}" = "daily" ]; then
  MODE="$1"
  shift
elif [[ " $* " = *" --refresh-today "* ]]; then
  MODE="card"
fi

if [ -n "${TENNIS_PYTHON_BIN:-}" ] && [ -x "$TENNIS_PYTHON_BIN" ]; then
  PYTHON_BIN="$TENNIS_PYTHON_BIN"
elif [ -x ".venv/bin/python" ]; then
  PYTHON_BIN=".venv/bin/python"
else
  PYTHON_BIN="python3"
fi

# deploy.sh fetches the live snapshot under the shared publication lock.
unset WC_DASHBOARD_BASE_SNAPSHOT

exec "$PYTHON_BIN" "$CONTROL_PLANE" --domain tennis --mode "$MODE" "$@"
