#!/bin/zsh
# 每季封存（seal）同篩選（run）嘅 launchd 入口。
# 一定要經 zsh 開：launchd 直接開系統 3.9 讀唔到外置碟嘅舊場次快照（I85）。
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"

cd "$PROJECT_ROOT"
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') quarterly $*"
PY="$("$PROJECT_ROOT/.agents/scripts/wc_python.sh" quarterly 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
exec "$PY" "$PROJECT_ROOT/.agents/skills/shared_wong_choi/quarterly_screen.py" "$@"
