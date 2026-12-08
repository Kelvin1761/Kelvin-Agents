#!/bin/zsh
# Install only after release approval. This script is not run by the screen.
set -eu
SKILL_DIR="${0:A:h}"
REPO_ROOT="${SKILL_DIR:h:h:h}"
LABEL="com.antigravity.central-wong-choi.quarterly-screen"
AGENTS_DIR="${WC_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${WC_LAUNCHCTL_BIN:-launchctl}"
TZ_NAME="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')"
[ "$TZ_NAME" = "Australia/Sydney" ] || { print -u2 -- 'Sydney timezone required'; exit 1; }
mkdir -p "$AGENTS_DIR" "$SKILL_DIR/scripts/logs"
STAGED="$(mktemp "$AGENTS_DIR/.quarterly-screen.XXXXXX")"
trap 'rm -f "$STAGED"' EXIT
/usr/bin/python3 - "$STAGED" "$REPO_ROOT" "$SKILL_DIR" "$LABEL" <<'PY'
import plistlib, sys
path, root, skill, label = sys.argv[1:]
payload = {'Label': label,
           'ProgramArguments': ['/usr/bin/python3', root + '/.agents/skills/shared_wong_choi/quarterly_screen.py', 'run', '--due'],
           'WorkingDirectory': root,
           'EnvironmentVariables': {'TZ': 'Australia/Sydney', 'PYTHONDONTWRITEBYTECODE': '1'},
           'StartCalendarInterval': [{'Month': m, 'Day': 1, 'Hour': 10, 'Minute': 0} for m in (1, 4, 7, 10)],
           'StandardOutPath': skill + '/scripts/logs/quarterly-screen.out',
           'StandardErrorPath': skill + '/scripts/logs/quarterly-screen.err'}
with open(path, 'wb') as f:
    plistlib.dump(payload, f)
PY
plutil -lint "$STAGED"
DEST="$AGENTS_DIR/$LABEL.plist"
DOMAIN="gui/$(id -u)"
# Avoid silently replacing an installed job without review.
[ ! -e "$DEST" ] || { print -u2 -- "already installed: $DEST"; exit 1; }
chmod 644 "$STAGED"
mv "$STAGED" "$DEST"
"$LAUNCHCTL" bootstrap "$DOMAIN" "$DEST"
"$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null
print -r -- 'quarterly screen installed: Sydney quarter start 10:00'
