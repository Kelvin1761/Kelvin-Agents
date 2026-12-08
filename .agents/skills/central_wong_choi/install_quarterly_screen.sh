#!/bin/zsh
# Install only after release approval. Do not run from the screen.
# 剩餘風險（Opus 2026-12-08 接受，Sol r5）：如果有程序唔理 installer lock、喺 `-ef` 同 `rm` 之間
# 或者存在檢查同 `ln` 之間改同名 plist／變成目錄，仍有極窄嘅 TOCTOU 窗口。呢個腳本只係發佈後人手跑一次，
# ~/Library/LaunchAgents 冇其他寫入者，所以唔再加複雜度；如果將來要自動重裝，要改成精確路徑 linkat 加 inode 鎖。
set -eu
SKILL_DIR="${0:A:h}"
REPO_ROOT="${SKILL_DIR:h:h:h}"
AGENTS_DIR="${WC_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${WC_LAUNCHCTL_BIN:-launchctl}"
TZ_NAME="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')"
[ "$TZ_NAME" = "Australia/Sydney" ] || { print -u2 -- 'Sydney timezone required'; exit 1; }
mkdir -p "$AGENTS_DIR" "$SKILL_DIR/scripts/logs"
DOMAIN="gui/$(id -u)"
LOCK_DIR="$AGENTS_DIR/.quarterly-install.lock"
mkdir "$LOCK_DIR" 2>/dev/null || { print -u2 -- 'quarterly installer is locked'; exit 1; }
STAGE_DIR=""
written=()
loaded=()
cleanup() {
  local result=$1
  trap - EXIT
  if (( result != 0 )); then
    for OLD in "${loaded[@]}"; do
      "$LAUNCHCTL" bootout "$DOMAIN/$OLD" 2>/dev/null || true
    done
    # 只刪仍然係今次落盤嗰個 inode 嘅檔（同 stage 檔 hard link），人哋換咗就唔掂。
    for OLD in "${written[@]}"; do
      [[ "$AGENTS_DIR/com.antigravity.central-wong-choi.quarterly-$OLD.plist" -ef "$STAGE_DIR/$OLD.plist" ]] \
        && rm -f "$AGENTS_DIR/com.antigravity.central-wong-choi.quarterly-$OLD.plist"
    done
  fi
  [[ -z "$STAGE_DIR" ]] || rm -rf "$STAGE_DIR"
  rmdir "$LOCK_DIR"
  exit $result
}
trap 'cleanup $?' EXIT
for KIND in seal screen; do
  LABEL="com.antigravity.central-wong-choi.quarterly-$KIND"
  DEST="$AGENTS_DIR/$LABEL.plist"
  [ ! -e "$DEST" ] || { print -u2 -- "already installed: $DEST"; exit 1; }
done
STAGE_DIR="$(mktemp -d "$AGENTS_DIR/.quarterly.XXXXXX")"
for KIND in seal screen; do
  LABEL="com.antigravity.central-wong-choi.quarterly-$KIND"
  /usr/bin/python3 - "$STAGE_DIR/$KIND.plist" "$REPO_ROOT" "$SKILL_DIR" "$LABEL" "$KIND" <<'PY'
import plistlib, sys
path, root, skill, label, kind = sys.argv[1:]
command = 'seal' if kind == 'seal' else 'run'
months = (3, 6, 9, 12) if kind == 'seal' else (1, 4, 7, 10)
day = 20 if kind == 'seal' else 8
payload = {'Label': label,
           'ProgramArguments': ['/usr/bin/python3', root + '/.agents/skills/shared_wong_choi/quarterly_screen.py', command, '--due'],
           'WorkingDirectory': root,
           'EnvironmentVariables': {'TZ': 'Australia/Sydney', 'PYTHONDONTWRITEBYTECODE': '1'},
           'StartCalendarInterval': [{'Month': m, 'Day': day, 'Hour': 10, 'Minute': 0} for m in months],
           'StandardOutPath': skill + '/scripts/logs/quarterly-' + kind + '.out',
           'StandardErrorPath': skill + '/scripts/logs/quarterly-' + kind + '.err'}
with open(path, 'wb') as f:
    plistlib.dump(payload, f)
PY
  plutil -lint "$STAGE_DIR/$KIND.plist"
done
for KIND in seal screen; do
  LABEL="com.antigravity.central-wong-choi.quarterly-$KIND"
  DEST="$AGENTS_DIR/$LABEL.plist"
  chmod 644 "$STAGE_DIR/$KIND.plist" || cleanup 1
  [[ ! -e "$DEST" && ! -L "$DEST" ]] || cleanup 1
  ln "$STAGE_DIR/$KIND.plist" "$DEST" || cleanup 1
  [[ "$DEST" -ef "$STAGE_DIR/$KIND.plist" ]] || cleanup 1
  written+=("$KIND")
  "$LAUNCHCTL" bootstrap "$DOMAIN" "$DEST" || cleanup 1
  loaded+=("$LABEL")
  "$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null || cleanup 1
done
print -r -- 'quarterly seal and screen installed'
