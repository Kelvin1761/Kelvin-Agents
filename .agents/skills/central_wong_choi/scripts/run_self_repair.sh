#!/bin/zsh
# 排程自動維修（launchd 每 30 分鐘）。參數照傳：預設 dry-run；--live 先真係修。
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"

: "${WONGCHOI_CONTROL_STATE_ROOT:=$HOME/WongChoiData/WongChoiControl}"
export WONGCHOI_CONTROL_STATE_ROOT
# --allow-llm-diagnosis 要搵到 claude CLI
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

[ -f "$HOME/.wongchoi_notify.env" ] && source "$HOME/.wongchoi_notify.env"

cd "$PROJECT_ROOT"
print -r -- "== $(date '+%Y-%m-%d %H:%M:%S') self-repair ${*:-(dry-run)}"
PY="$("$PROJECT_ROOT/.agents/scripts/wc_python.sh" self-repair 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3
# 漏班核對兼補跑（2026-12-27）：自己嘅開關 WC_MISSED_SLOT_CATCHUP（預設開，0 = 關）；出錯唔阻維修
# 參數有 --live 而冇 -h／--help 先真補跑（正式 plist：--live --allow-llm-diagnosis）；其他一律 dry-run。
# catchup-mode-begin
catchup_args=(--dry-run)
catchup_live=0 catchup_help=0
for catchup_arg in "$@"; do
  case "$catchup_arg" in
    --live) catchup_live=1 ;;
    -h|--help) catchup_help=1 ;;
  esac
done
if (( catchup_live && ! catchup_help )); then
  catchup_args=()
fi
# catchup-mode-end
# 每週輪值成績單：Colab 隊列長跑幾個鐘時佢嗰班開唔到，呢度補出（一日一次，自己有鎖同去重；2026-12-29）
if (( catchup_live && ! catchup_help )); then
  "$PY" "$PROJECT_ROOT/.agents/scripts/weekly_scorecard.py" || true
fi
"$PY" "$PROJECT_ROOT/.agents/scripts/missed_slot_catchup.py" "${catchup_args[@]}" || true
exec /usr/bin/caffeinate -ims "$PY" "$PROJECT_ROOT/.agents/scripts/self_repair.py" "$@"
