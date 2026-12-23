#!/bin/sh
# 照鎖版本檔重砌 3.12 環境（新機還原用）。唔會改任何排程；切換睇 wc_python.sh。
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
VENV="${1:-$HOME/.venvs/wongchoi-312}"
UV="${UV:-$HOME/.local/bin/uv}"
[ -x "$VENV/bin/python" ] || "$UV" venv --python 3.12 "$VENV"
"$UV" pip install --python "$VENV/bin/python" --require-hashes --only-binary :all: -r "$ROOT/requirements/python312.lock"
"$VENV/bin/python" -c 'import numpy, pandas, scipy, sklearn, pydantic, playwright; print("ok")'
