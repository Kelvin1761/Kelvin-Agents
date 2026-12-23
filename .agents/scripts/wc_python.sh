#!/bin/sh
# 印出某條排程應該用邊個 Python。用法：PY="$(wc_python.sh <lane>)"
# 名單（每行一條 lane）：<WongChoiControl>/python312.lanes。刪走嗰行＝即刻退回 3.9，唔使發佈。
# 3.12 環境唔存在或者開唔到，一律用返系統 3.9，排程唔會因為呢個檔停。
LANES="${WC_PYTHON_LANES:-$HOME/WongChoiData/WongChoiControl/python312.lanes}"
NEW="${WC_PYTHON312:-$HOME/.venvs/wongchoi-312/bin/python}"
if [ -n "${1:-}" ] && grep -qxF -- "$1" "$LANES" 2>/dev/null \
  && "$NEW" -c 'import sys, numpy, pydantic, requests; sys.exit(sys.version_info[:2] != (3, 12))' >/dev/null 2>&1; then
  printf '%s\n' "$NEW"
else
  printf '%s\n' /usr/bin/python3
fi
