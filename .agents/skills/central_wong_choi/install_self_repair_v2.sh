#!/bin/zsh
# Install the v2 worker and saver; independent of the production installer.
set -eu
SKILL_DIR="${0:A:h}"
PROJECT_ROOT="${SKILL_DIR:h:h:h}"
UID_NUM="$(id -u)"
LAUNCH_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$SKILL_DIR/scripts/logs"
PYTHON_BIN="$(command -v python3)"
MODE="${1:-install}"
if [[ $# -gt 1 || ( "$MODE" != install && "$MODE" != --status && "$MODE" != --uninstall ) ]]; then
  print -u2 -- 'Usage: install_self_repair_v2.sh [--status|--uninstall]'
  exit 2
fi
for job in worker saver; do
  label="com.antigravity.central-wong-choi.self-repair-$job"
  dest="$LAUNCH_DIR/$label.plist"
  if [[ "$MODE" == --status ]]; then
    launchctl print "gui/$UID_NUM/$label" 2>/dev/null | grep -E 'state =|last exit code|runs =' || print -r -- "$label: 未安裝"
    continue
  fi
  if [[ "$MODE" == --uninstall ]]; then
    launchctl bootout "gui/$UID_NUM" "$dest" 2>/dev/null || true
    rm -f "$dest"
    continue
  fi
  mkdir -p "$LAUNCH_DIR" "$LOG_DIR"
  interval=1800
  [[ "$job" == saver ]] && interval=3600
  "$PYTHON_BIN" - "$dest" "$label" "$PROJECT_ROOT" "$job" "$interval" "$LOG_DIR" "$PYTHON_BIN" <<'PY'
import plistlib, sys
from pathlib import Path
path, label, root, job, interval, logs, python = sys.argv[1:]
data = {'Label': label, 'ProgramArguments': [python, f'{root}/.agents/skills/shared_wong_choi/self_repair_{job}.py'],
        'WorkingDirectory': root, 'StartInterval': int(interval), 'RunAtLoad': False,
        'StandardOutPath': f'{logs}/self-repair-{job}.out', 'StandardErrorPath': f'{logs}/self-repair-{job}.err',
        'ProcessType': 'Background', 'Nice': 10}
Path(path).write_bytes(plistlib.dumps(data))
PY
  plutil -lint "$dest" >/dev/null
  chmod 644 "$dest"
  launchctl bootout "gui/$UID_NUM" "$dest" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_NUM" "$dest"
  launchctl enable "gui/$UID_NUM/$label"
  print -r -- "已安裝 $label ($interval 秒)"
done
