#!/usr/bin/env bash
# 重開機前檢查：只讀列出而家行緊嘅 Wong Choi 排程同保存程序（唔會 kill 任何嘢）。
#
#   ./重開前.sh
#
# 退出碼：0 = 冇行緊，可以重開；1 = 有行緊，建議等完再重開。
set -euo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "用法：./重開前.sh（只讀檢查 AU／HKJC／NBA／網球排程同 保存.sh 係咪行緊；唔會 kill 任何程序）"
  exit 0
fi

SELF_PID="$$"
PARENT_PID="${PPID:-0}"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  RED=$'\033[1;31m'
  GREEN=$'\033[1;32m'
  YELLOW=$'\033[1;33m'
  RESET=$'\033[0m'
else
  RED=""
  GREEN=""
  YELLOW=""
  RESET=""
fi

PS_OUT="$(ps -ax -o pid=,etime=,command= 2>/dev/null || true)"

MATCHED=()
MAX_WAIT_MIN=0

add_match() {
  local pid="$1" etime="$2" label="$3" wait_min="$4" cmd="$5"
  MATCHED+=("  • PID ${pid}  已跑 ${etime}  [${label}]  建議等：約 ${wait_min} 分鐘內")
  MATCHED+=("      ${cmd:0:120}")
  if [ "$wait_min" -gt "$MAX_WAIT_MIN" ]; then
    MAX_WAIT_MIN="$wait_min"
  fi
}

while IFS= read -r line; do
  [ -z "$line" ] && continue
  # Strip leading spaces and split into pid, etime, cmd
  trimmed="${line#"${line%%[![:space:]]*}"}"
  pid="${trimmed%%[[:space:]]*}"
  rest="${trimmed#"$pid"}"
  rest="${rest#"${rest%%[![:space:]]*}"}"
  etime="${rest%%[[:space:]]*}"
  cmd="${rest#"$etime"}"
  cmd="${cmd#"${cmd%%[![:space:]]*}"}"

  # Skip invalid pid, self, parent, and grep/ps commands
  case "$pid" in
    ''|*[!0-9]*) continue ;;
  esac
  if [ "$pid" = "$SELF_PID" ] || [ "$pid" = "$PARENT_PID" ]; then
    continue
  fi
  case "$cmd" in
    *"重開前.sh"*|*"grep "*|*"ps -ax"*) continue ;;
  esac

  case "$cmd" in
    *"au_daily_schedule.py"*|*"run_au_daily_schedule.sh"*)
      if [[ "$cmd" == *"evening-analyse"* ]]; then
        add_match "$pid" "$etime" "AU 晚更分析 (19:00)" 60 "$cmd"
      elif [[ "$cmd" == *"evening"* ]]; then
        add_match "$pid" "$etime" "AU 晚更 (22:30)" 45 "$cmd"
      else
        add_match "$pid" "$etime" "AU 排程" 30 "$cmd"
      fi
      ;;
    *"au_healthcheck.py"*|*"au_mobile_sectionals.py"*)
      add_match "$pid" "$etime" "AU 輔助" 15 "$cmd"
      ;;
    *"hkjc_daily_schedule.py"*|*"run_hkjc_daily_schedule.sh"*)
      add_match "$pid" "$etime" "HKJC 排程" 45 "$cmd"
      ;;
    *"nba_daily_schedule.py"*|*"run_nba_daily_schedule.sh"*|*"run_nba_bet_return.sh"*)
      add_match "$pid" "$etime" "NBA 排程" 30 "$cmd"
      ;;
    *"tennis_daily_schedule.py"*|*"run_tennis_daily_schedule.sh"*|*"tennis_card_recovery.py"*|*"tennis_preclose_refresh.py"*|*"tennis_settle_tick.py"*|*"tennis_betfair_tick.py"*)
      add_match "$pid" "$etime" "網球排程" 30 "$cmd"
      ;;
    *"保存.sh"*|*"scoped_release.py"*)
      add_match "$pid" "$etime" "保存 / release" 10 "$cmd"
      ;;
  esac
done <<< "$PS_OUT"

if [ "${#MATCHED[@]}" -gt 0 ]; then
  echo "${RED}⚠️  警告：偵測到以下 Wong Choi 工作仍然執行中，暫時唔好重開機！${RESET}"
  echo
  for entry in "${MATCHED[@]}"; do
    echo "$entry"
  done
  echo
  echo "${YELLOW}建議：等約 ${MAX_WAIT_MIN} 分鐘（完成後再跑一次 ./重開前.sh 確認）。本腳本唔會 kill 任何程序。${RESET}"
  exit 1
fi

echo "${GREEN}✅ 冇偵測到行緊嘅 AU／HKJC／NBA／網球 scheduler 或 保存.sh —— 可以安心重開機。${RESET}"
exit 0
