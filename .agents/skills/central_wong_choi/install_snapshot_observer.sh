#!/bin/zsh
# Install after release approval only. Same installer-lock and inode rollback as quarterly.
set -eu
SKILL_DIR="${0:A:h}"
REPO_ROOT="${SKILL_DIR:h:h:h}"
AGENTS_DIR="${WC_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${WC_LAUNCHCTL_BIN:-launchctl}"
TZ_NAME="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')"
[ "$TZ_NAME" = "Australia/Sydney" ] || { print -u2 -- 'Sydney timezone required'; exit 1; }
mkdir -p "$AGENTS_DIR" "$SKILL_DIR/scripts/logs"
DOMAIN="gui/$(id -u)"
LOCK_DIR="$AGENTS_DIR/.snapshot-observer-install.lock"
mkdir "$LOCK_DIR" 2>/dev/null || { print -u2 -- 'snapshot observer installer is locked'; exit 1; }
STAGE_DIR=""
written=0
loaded=0
LABEL="com.antigravity.central-wong-choi.snapshot-observer"
DEST="$AGENTS_DIR/$LABEL.plist"
cleanup() {
  local result=$1
  trap - EXIT
  if (( result != 0 )); then
    (( ! loaded )) || "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    if (( written )); then
      [[ "$DEST" -ef "$STAGE_DIR/job.plist" ]] && rm -f "$DEST"
    fi
  fi
  [[ -z "$STAGE_DIR" ]] || rm -rf "$STAGE_DIR"
  rmdir "$LOCK_DIR"
  exit $result
}
trap 'cleanup $?' EXIT
[[ ! -e "$DEST" && ! -L "$DEST" ]] || { print -u2 -- "already installed: $DEST"; exit 1; }
STAGE_DIR="$(mktemp -d "$AGENTS_DIR/.snapshot-observer.XXXXXX")"
/usr/bin/python3 - "$STAGE_DIR/job.plist" "$REPO_ROOT" "$SKILL_DIR" "$LABEL" <<'PY'
import plistlib, sys
path, root, skill, label = sys.argv[1:]
payload = {'Label': label,
           'ProgramArguments': ['/usr/bin/python3', root + '/.agents/skills/shared_wong_choi/learning_snapshot_observer.py', 'observe'],
           'WorkingDirectory': root,
           'EnvironmentVariables': {'TZ': 'Australia/Sydney', 'PYTHONDONTWRITEBYTECODE': '1'},
           'StartInterval': 900,
           'StandardOutPath': skill + '/scripts/logs/snapshot-observer.out',
           'StandardErrorPath': skill + '/scripts/logs/snapshot-observer.err'}
with open(path, 'wb') as f:
    plistlib.dump(payload, f)
PY
plutil -lint "$STAGE_DIR/job.plist"
chmod 644 "$STAGE_DIR/job.plist"
[[ ! -e "$DEST" && ! -L "$DEST" ]] || exit 1
ln "$STAGE_DIR/job.plist" "$DEST"
[[ "$DEST" -ef "$STAGE_DIR/job.plist" ]] || exit 1
written=1
"$LAUNCHCTL" bootstrap "$DOMAIN" "$DEST"
loaded=1
"$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null
print -r -- 'snapshot observer installed'
