#!/bin/bash
set -u

# Kelvin 12-18 批准：預覽推 KV。
export WC_BENTER_KV_PUSH=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
CONTROL_PLANE="$REPO_ROOT/.agents/skills/shared_wong_choi/control_plane.py"
NETWORK_READINESS="$REPO_ROOT/.agents/skills/shared_wong_choi/network_readiness.py"
MODE="${1:-watch}"
[ "$#" -gt 0 ] && shift

cd "$REPO_ROOT" || exit 1
PY="$("$REPO_ROOT/.agents/scripts/wc_python.sh" hkjc 2>/dev/null || true)"; [ -x "$PY" ] || PY=/usr/bin/python3

# `live` wakes every minute on race nights to fetch each race 5 minutes after its
# start (hkjc_live_results.py). It skips the self-update below (the other jobs keep
# the worktree current) and the control plane (it is a results collector, not a
# prediction run), and it never sends Telegram.
if [ "$MODE" = "live" ]; then
  NOTIFY_ENV="${WC_NOTIFY_ENV_FILE:-$HOME/.wongchoi_notify.env}"
  [ -f "$NOTIFY_ENV" ] && source "$NOTIFY_ENV"
  export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
  exec "$PY" "$SCRIPT_DIR/hkjc_live_results.py" "$@"
fi

# 睡醒即開工可能 Wi-Fi／DNS 未就緒；先喺未揸更新鎖同排程鎖之前等網絡就緒（退避休眠共 5 分 45 秒，未計 DNS 查詢耗時）。
# 重定向 stdout 去 stderr，免得預檢訊息更新 launchd-*.log 令 job_freshness 誤判輸出新鮮。
# 超時照開工，保留原有重試同 fail-closed 行為；`live` 每分鐘跑一次，已經喺上面提前跳出。
if ! "$PY" "$NETWORK_READINESS" \
    --host github.com \
    --host wongchoi-dashboard.pages.dev \
    --host racing.hkjc.com >&2; then
  echo "⚠️ 網絡 readiness 等候完仍未齊；照開工，遠端步驟會按原有安全規則重試／fail closed" >&2
fi

# Pull the shared scheduler worktree forward before starting.  Failure is
# deliberately non-fatal: the run can continue on the currently checked-out
# version and the helper emits the operational warning.
"$PY" "$REPO_ROOT/.agents/scripts/wongchoi_self_update.py" "$REPO_ROOT" || true

# Reuse AU Wong Choi's existing bot/chat without copying credentials into the repo.
NOTIFY_ENV="${WC_NOTIFY_ENV_FILE:-$HOME/.wongchoi_notify.env}"
[ -f "$NOTIFY_ENV" ] && source "$NOTIFY_ENV"

export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# Weekly is a model-promotion review gate, not a normal event lifecycle run.
# Keep it outside the prediction control contract.
# Weekly is a release review and intraday is a read-only prospective evidence
# collector; neither is a new event prediction lifecycle run.
if [ "$MODE" = "weekly" ] || [ "$MODE" = "intraday" ]; then
  exec /usr/bin/caffeinate -ims "$PY" "$SCRIPT_DIR/hkjc_daily_schedule.py" --mode "$MODE" "$@"
fi
exec /usr/bin/caffeinate -ims "$PY" "$CONTROL_PLANE" --domain hkjc --mode "$MODE" "$@"
