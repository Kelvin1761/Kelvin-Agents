#!/bin/zsh
# Transactional one-checkout launchd cutover for Central/HKJC/NBA/Tennis.
# AU is deliberately not reinstalled: this script is invoked by the AU
# Telegram poller itself, and booting out that label would kill activation.
set -eu

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h}"
AGENTS_DIR="${WC_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${WC_LAUNCHCTL_BIN:-launchctl}"
DOMAIN="gui/$(id -u)"
RUNTIME_CHECK="$PROJECT_ROOT/.agents/skills/shared_wong_choi/runtime_launchd.py"
TENNIS_RUNTIME_ROOT="${WC_TENNIS_RUNTIME_ROOT:-$HOME/Antigravity-repo/tennis-wong-choi}"
TENNIS_PYTHON_BIN="${TENNIS_PYTHON_BIN:-$TENNIS_RUNTIME_ROOT/.venv/bin/python}"
TENNIS_DB_POINTER="${WC_TENNIS_DB_POINTER:-$HOME/.wongchoi_tennis_db}"
# Kelvin pauses a job by parking its plist in <control>/paused-launchd
# (AGENTS.md, research-review 2026-11-25). A cutover must keep it paused:
# 2026-12-08 05:54 this installer silently reinstalled research-review.
# WC_PAUSED_LAUNCHD_ROOT is set by release activation for pause lookups only;
# it must not leak into installers' own control-root handling.
CONTROL_STATE_ROOT="${WC_PAUSED_LAUNCHD_ROOT:-${WONGCHOI_CONTROL_STATE_ROOT:-$HOME/WongChoiData/WongChoiControl}}"
RESEARCH_LABEL=com.antigravity.central-wong-choi.research-review
label_paused() {
  [ -f "$CONTROL_STATE_ROOT/paused-launchd/$1.plist" ]
}
research_paused() {
  label_paused "$RESEARCH_LABEL"
}

LABELS=(
  com.antigravity.hkjc-wong-choi.intraday
  com.antigravity.hkjc-wong-choi.lineup
  com.antigravity.hkjc-wong-choi.live
  com.antigravity.hkjc-wong-choi.postrace
  com.antigravity.hkjc-wong-choi.prerace
  com.antigravity.hkjc-wong-choi.recovery
  com.antigravity.hkjc-wong-choi.startup
  com.antigravity.hkjc-wong-choi.watch
  com.antigravity.hkjc-wong-choi.weekly
  com.antigravity.nba-wong-choi.bet-return
  com.antigravity.nba-wong-choi.final-refresh
  com.antigravity.nba-wong-choi.health
  com.antigravity.nba-wong-choi.postgame
  com.antigravity.nba-wong-choi.production
  com.antigravity.nba-wong-choi.startup
  com.antigravity.nba-wong-choi.warmup
  com.antigravity.nba-wong-choi.warmup-retry
  com.antigravity.tennis-wong-choi.card
  com.antigravity.tennis-wong-choi.daily
  com.antigravity.tennis-wong-choi.recovery
  com.antigravity.tennis-wong-choi.preclose
  com.antigravity.tennis-wong-choi.night
  com.antigravity.tennis-wong-choi.settle
  com.antigravity.tennis-wong-choi.betfair
  com.antigravity.central-wong-choi.durability
  com.antigravity.central-wong-choi.research-review
)
AU_LABELS=(
  com.antigravity.au-wong-choi.bot
  com.antigravity.au-wong-choi.boot-recovery
  com.antigravity.au-wong-choi.evening-analyse
  com.antigravity.au-wong-choi.evening
  com.antigravity.au-wong-choi.healthcheck
  com.antigravity.au-wong-choi.morning
)
AU_NEW_LABELS=(
  com.antigravity.au-wong-choi.evening-analyse
  com.antigravity.au-wong-choi.boot-recovery
)
AU_EVENING_LABEL=com.antigravity.au-wong-choi.evening
AU_SCRIPT_DIR="$PROJECT_ROOT/.agents/skills/au_racing/au_daily_auto"
AU_MISSING_NEW_LABELS=()
AU_INSTALLED_NEW_LABELS=()
AU_UPDATED_EVENING_PLIST=0

snapshot_pointer() {
  local destination="$1"
  [[ "$TENNIS_DB_POINTER" == /* && "$TENNIS_DB_POINTER" != *$'\n'* ]] || return 1
  if [ -L "$TENNIS_DB_POINTER" ] || { [ -e "$TENNIS_DB_POINTER" ] && [ ! -f "$TENNIS_DB_POINTER" ]; }; then
    print -u2 -- "unsafe Tennis DB pointer"
    return 1
  fi
  if [ -f "$TENNIS_DB_POINTER" ]; then
    [ "$(wc -c < "$TENNIS_DB_POINTER")" -le 4096 ] || return 1
    cp -p "$TENNIS_DB_POINTER" "$destination/.tennis-db-pointer-original" || return 1
    cmp -s "$TENNIS_DB_POINTER" "$destination/.tennis-db-pointer-original" || return 1
  fi
  print -r -- "$TENNIS_DB_POINTER" > "$destination/.tennis-db-pointer-path" || return 1
  print -r -- "$TENNIS_RUNTIME_ROOT/tennis_wc.db" > "$destination/.tennis-db-pointer-candidate" || return 1
}

restore_pointer() {
  local source="$1" bound restore_tmp item
  # Older snapshots predate pointer coverage; never infer their prior value.
  if [ ! -e "$source/.tennis-db-pointer-path" ] && [ ! -L "$source/.tennis-db-pointer-path" ]; then
    return 0
  fi
  for item in path candidate; do
    [ -f "$source/.tennis-db-pointer-$item" ] && [ ! -L "$source/.tennis-db-pointer-$item" ] || return 1
    [ "$(wc -c < "$source/.tennis-db-pointer-$item")" -le 4096 ] || return 1
  done
  IFS= read -r bound < "$source/.tennis-db-pointer-path"
  [ "$bound" = "$TENNIS_DB_POINTER" ] || return 1
  if [ -e "$source/.tennis-db-pointer-original" ] || [ -L "$source/.tennis-db-pointer-original" ]; then
    [ -f "$source/.tennis-db-pointer-original" ] && [ ! -L "$source/.tennis-db-pointer-original" ] || return 1
    [ "$(wc -c < "$source/.tennis-db-pointer-original")" -le 4096 ] || return 1
  fi
  [ ! -L "$TENNIS_DB_POINTER" ] || return 1
  if [ -e "$TENNIS_DB_POINTER" ]; then
    [ -f "$TENNIS_DB_POINTER" ] || return 1
    [ "$(wc -c < "$TENNIS_DB_POINTER")" -le 4096 ] || return 1
    if [ -f "$source/.tennis-db-pointer-original" ] && cmp -s "$TENNIS_DB_POINTER" "$source/.tennis-db-pointer-original"; then
      return 0
    fi
    cmp -s "$TENNIS_DB_POINTER" "$source/.tennis-db-pointer-candidate" || {
      print -u2 -- "Tennis DB pointer rollback blocked: concurrent change"
      return 1
    }
    if [ -f "$source/.tennis-db-pointer-original" ]; then
      [ ! -L "$source/.tennis-db-pointer-original" ] || return 1
      restore_tmp="$(mktemp "${TENNIS_DB_POINTER}.restore.XXXXXX")" || return 1
      cp -p "$source/.tennis-db-pointer-original" "$restore_tmp" || { rm -f -- "$restore_tmp"; return 1; }
      mv -f -- "$restore_tmp" "$TENNIS_DB_POINTER" || { rm -f -- "$restore_tmp"; return 1; }
    else
      rm -f -- "$TENNIS_DB_POINTER" || return 1
    fi
  elif [ -f "$source/.tennis-db-pointer-original" ]; then
    print -u2 -- "Tennis DB pointer rollback blocked: concurrent removal"
    return 1
  fi
  return 0
}

snapshot_runtime() {
  local destination="$1"
  if [ -e "$destination" ] && [ -n "$(find "$destination" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]; then
    print -u2 -- "snapshot destination is not empty: $destination"
    return 1
  fi
  mkdir -p "$destination"
  snapshot_pointer "$destination" || return 1
  for label in $LABELS; do
    local source="$AGENTS_DIR/$label.plist"
    [ ! -f "$source" ] || cp -p "$source" "$destination/$label.plist"
  done
  : > "$destination/.complete"
}

label_loaded() {
  "$LAUNCHCTL" print "$DOMAIN/$1" >/dev/null 2>&1
}

# bootout returns while a running job (e.g. a RunAtLoad startup run the
# candidate installer just launched) is still exiting; bootstrapping during
# that window fails. 2026-11-10: exactly this left hkjc-wong-choi.startup
# unloaded after rollback. Wait for the unload, then retry the bootstrap.
wait_unloaded() {
  local polls=0
  while label_loaded "$1"; do
    polls=$((polls + 1))
    [ "$polls" -le "${WC_RESTORE_UNLOAD_POLLS:-100}" ] || return 1
    sleep "${WC_RESTORE_POLL_SECONDS:-0.2}"
  done
}

bootstrap_label() {
  local label="$1" target="$2" attempt
  for attempt in 1 2 3 4 5; do
    "$LAUNCHCTL" bootstrap "$DOMAIN" "$target" >/dev/null 2>&1 && return 0
    sleep "${WC_RESTORE_RETRY_SECONDS:-1}"
    wait_unloaded "$label" || return 1
  done
  return 1
}

restore_runtime() {
  local source="$1"
  [ -f "$source/.complete" ] || {
    print -u2 -- "invalid runtime snapshot: $source"
    return 1
  }
  local failed=0
  restore_pointer "$source" || return 1
  mkdir -p "$AGENTS_DIR"
  for label in $LABELS; do
    local target="$AGENTS_DIR/$label.plist"
    if [ "$label" = "$RESEARCH_LABEL" ] && research_paused; then
      # The pause marker as of now wins over whatever the snapshot captured.
      "$LAUNCHCTL" bootout "$DOMAIN/$label" >/dev/null 2>&1 || true
      wait_unloaded "$label" || { print -u2 -- "restore: $label still loaded after bootout"; failed=1; }
      rm -f "$target" || { print -u2 -- "restore: remove failed: $label"; failed=1; }
      continue
    fi
    if [ -f "$source/$label.plist" ]; then
      # Byte-identical and loaded means the loaded definition already is the
      # snapshot. Reloading it would only SIGTERM a run in flight.
      if [ -f "$target" ] && [ ! -L "$target" ] && cmp -s "$source/$label.plist" "$target" && label_loaded "$label"; then
        continue
      fi
      "$LAUNCHCTL" bootout "$DOMAIN/$label" >/dev/null 2>&1 || true
      wait_unloaded "$label" || { print -u2 -- "restore: $label still loaded after bootout"; failed=1; continue; }
      cp -p "$source/$label.plist" "$target" || { print -u2 -- "restore: copy failed: $label"; failed=1; continue; }
      bootstrap_label "$label" "$target" || { print -u2 -- "restore: bootstrap failed: $label"; failed=1; continue; }
      "$LAUNCHCTL" enable "$DOMAIN/$label" >/dev/null 2>&1 || { print -u2 -- "restore: enable failed: $label"; failed=1; }
    else
      "$LAUNCHCTL" bootout "$DOMAIN/$label" >/dev/null 2>&1 || true
      rm -f "$target" || { print -u2 -- "restore: remove failed: $label"; failed=1; }
    fi
  done
  return "$failed"
}

status_runtime() {
  local args=(
    "$RUNTIME_CHECK"
    --repo-root "$PROJECT_ROOT"
    --production-root "$PROJECT_ROOT"
  )
  if [ -n "${WC_LAUNCH_AGENTS_DIR:-}" ]; then
    args+=(--launch-agents-root "$AGENTS_DIR")
  fi
  [ "${WC_RUNTIME_NO_PROBE:-0}" != "1" ] || args+=(--no-probe)
  if [ "${WC_ALLOW_AU_BOT_UNLOADED:-0}" = "1" ]; then
    args+=(--allow-unloaded-label com.antigravity.au-wong-choi.bot)
  fi
  /usr/bin/python3 "${args[@]}"
}

case "${1:-}" in
  --snapshot)
    [ -n "${2:-}" ] || { print -u2 -- "--snapshot requires a directory"; exit 2; }
    snapshot_runtime "$2"
    exit 0
    ;;
  --restore)
    [ -n "${2:-}" ] || { print -u2 -- "--restore requires a directory"; exit 2; }
    restore_runtime "$2"
    exit $?
    ;;
  --status)
    status_runtime
    exit $?
    ;;
  "") ;;
  *) print -u2 -- "usage: $0 [--snapshot DIR|--restore DIR|--status]"; exit 2 ;;
esac

TZ_NAME="$(readlink /etc/localtime | sed 's#.*/zoneinfo/##')"
[ "$TZ_NAME" = "Australia/Sydney" ] || {
  print -u2 -- "local timezone is $TZ_NAME, not Australia/Sydney"
  exit 1
}

for script in \
  "$PROJECT_ROOT/.agents/skills/hkjc_racing/hkjc_daily_auto/install_macos_launchd.sh" \
  "$PROJECT_ROOT/.agents/skills/nba/nba_daily_auto/install_macos_launchd.sh" \
  "$PROJECT_ROOT/tennis-wong-choi/scripts/install_macos_launchd.sh" \
  "$PROJECT_ROOT/.agents/skills/central_wong_choi/install_macos_launchd.sh"; do
  [ -f "$script" ] || { print -u2 -- "missing installer: $script"; exit 1; }
done
[ -f "$TENNIS_RUNTIME_ROOT/tennis_wc.db" ] || {
  print -u2 -- "live Tennis database missing: $TENNIS_RUNTIME_ROOT/tennis_wc.db"
  exit 1
}
[ ! -f "$AGENTS_DIR/com.antigravity.nba-wong-choi.pregame.plist" ] || {
  print -u2 -- "legacy NBA pregame plist is still active; disable it before unified cutover"
  exit 1
}
[ -x "$TENNIS_PYTHON_BIN" ] || {
  print -u2 -- "Tennis runtime interpreter is missing: $TENNIS_PYTHON_BIN"
  exit 1
}
# Reject an unsafe NBA polling cadence before snapshotting or touching any plist.
print -r -- "runtime cutover stage: NBA result timer preflight"
/usr/bin/python3 "$PROJECT_ROOT/.agents/skills/nba/nba_daily_auto/verify_results_timer.py" \
  "$PROJECT_ROOT/.agents/skills/nba/nba_daily_auto/launchd/com.antigravity.nba-wong-choi.postgame.plist.template"
print -r -- "runtime cutover stage: interpreter preflight"
"$TENNIS_PYTHON_BIN" -c 'import curl_cffi' || {
  print -u2 -- "Tennis runtime interpreter is missing curl_cffi: $TENNIS_PYTHON_BIN"
  exit 1
}
print -r -- "runtime cutover stage: SQLite preflight"
/usr/bin/python3 - "$TENNIS_RUNTIME_ROOT/tennis_wc.db" <<'PY'
import sqlite3, sys
with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as conn:
    result = conn.execute("PRAGMA quick_check(1)").fetchone()
if not result or result[0] != "ok":
    raise SystemExit(f"Tennis SQLite quick_check failed: {result}")
PY

# Refuse to boot out a live domain run. The Telegram poller is intentionally
# excluded because it is the caller and AU is not reinstalled.
print -r -- "runtime cutover stage: active-run preflight"
if pgrep -f '(^|/)([Pp]ython[0-9.]*)([[:space:]]+-[A-Za-z]+)*[[:space:]]+[^[:space:]]*/(hkjc_daily_schedule.py|nba_daily_schedule.py|tennis_daily_schedule.py|tennis_card_recovery.py)([[:space:]]|$)' >/dev/null 2>&1; then
  print -u2 -- "a HKJC/NBA/Tennis automation run is active; cutover deferred"
  exit 1
fi

# AU must already be on this checkout. This proves we can leave its bot loaded
# while the approval command completes.
# Newly introduced AU plists (evening-analyse, boot-recovery) may be absent when
# upgrading an older checkout: queue them for auto-install unless paused.
print -r -- "runtime cutover stage: AU preflight"
for label in $AU_LABELS; do
  plist="$AGENTS_DIR/$label.plist"
  if (( ${AU_NEW_LABELS[(Ie)$label]} )) && label_paused "$label"; then
    print -r -- "AU new plist paused (paused-launchd marker); skipping preflight and install: $label"
    continue
  fi
  if [ ! -f "$plist" ]; then
    if (( ${AU_NEW_LABELS[(Ie)$label]} )); then
      template="$AU_SCRIPT_DIR/launchd/$label.plist.template"
      [ -f "$template" ] || { print -u2 -- "missing AU plist template: $label"; exit 1; }
      AU_MISSING_NEW_LABELS+=("$label")
      print -r -- "AU new plist missing; will auto-install after snapshot: $label"
      continue
    fi
    print -u2 -- "missing AU runtime plist: $label"
    exit 1
  fi
  /usr/bin/plutil -convert json -o - "$plist" \
    | /usr/bin/python3 -c '
import json, sys
payload = json.load(sys.stdin)
expected = sys.argv[1]
values = [str(value) for value in payload.get("ProgramArguments") or []]
working = payload.get("WorkingDirectory")
if working:
    values.append(str(working))
raise SystemExit(0 if any(value.startswith(expected) for value in values) else 1)
' "$AU_SCRIPT_DIR/" || {
        print -u2 -- "AU runtime is not on the activation checkout: $label"
        exit 1
      }
done

print -r -- "runtime cutover stage: snapshot"
SNAPSHOT="$(mktemp -d -t wc-runtime-cutover)"
snapshot_runtime "$SNAPSHOT"
COMPLETED=0
POINTER_TMP=""
cleanup() {
  local original_status=$?
  trap - EXIT HUP INT TERM
  if [ "$COMPLETED" -ne 1 ]; then
    print -u2 -- "runtime cutover failed; restoring previous launchd plists"
    for label in $AU_INSTALLED_NEW_LABELS; do
      "$LAUNCHCTL" bootout "$DOMAIN/$label" >/dev/null 2>&1 || true
      rm -f -- "$AGENTS_DIR/$label.plist"
    done
    if [ "$AU_UPDATED_EVENING_PLIST" -eq 1 ] && [ -f "$SNAPSHOT/$AU_EVENING_LABEL.plist" ]; then
      evening_dest="$AGENTS_DIR/$AU_EVENING_LABEL.plist"
      cp -p "$SNAPSHOT/$AU_EVENING_LABEL.plist" "$evening_dest" || print -u2 -- "CRITICAL: AU evening plist restore failed"
      "$LAUNCHCTL" bootout "$DOMAIN/$AU_EVENING_LABEL" >/dev/null 2>&1 || true
      bootstrap_label "$AU_EVENING_LABEL" "$evening_dest" || print -u2 -- "CRITICAL: AU evening plist restore bootstrap failed"
      "$LAUNCHCTL" enable "$DOMAIN/$AU_EVENING_LABEL" >/dev/null 2>&1 || true
    fi
    restore_runtime "$SNAPSHOT" || print -u2 -- "CRITICAL: launchd plist restore failed"
  fi
  [ -z "$POINTER_TMP" ] || rm -f -- "$POINTER_TMP"
  rm -rf -- "$SNAPSHOT"
  exit "$original_status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Publish configuration only after every preflight and with rollback armed.
if [ -f "$SNAPSHOT/.tennis-db-pointer-original" ]; then
  cmp -s "$TENNIS_DB_POINTER" "$SNAPSHOT/.tennis-db-pointer-original" || exit 1
else
  [ ! -e "$TENNIS_DB_POINTER" ] && [ ! -L "$TENNIS_DB_POINTER" ] || exit 1
fi
POINTER_TMP="$(mktemp "${TENNIS_DB_POINTER}.publish.XXXXXX")"
cp "$SNAPSHOT/.tennis-db-pointer-candidate" "$POINTER_TMP"
chmod 644 "$POINTER_TMP"
mv -f -- "$POINTER_TMP" "$TENNIS_DB_POINTER"

for label in $AU_MISSING_NEW_LABELS; do
  if label_paused "$label"; then
    print -r -- "AU new plist paused (paused-launchd marker); keeping it uninstalled: $label"
    continue
  fi
  template="$AU_SCRIPT_DIR/launchd/$label.plist.template"
  dest="$AGENTS_DIR/$label.plist"
  mkdir -p "$AGENTS_DIR" "$AU_SCRIPT_DIR/logs"
  sed -e "s#__SCRIPT_DIR__#$AU_SCRIPT_DIR#g" -e "s#__PROJECT_ROOT__#$PROJECT_ROOT#g" \
    "$template" > "$dest"
  chmod 644 "$dest"
  AU_INSTALLED_NEW_LABELS+=("$label")
  "$LAUNCHCTL" bootout "$DOMAIN" "$dest" >/dev/null 2>&1 || true
  bootstrap_label "$label" "$dest" || { print -u2 -- "AU new plist bootstrap failed: $label"; exit 1; }
  "$LAUNCHCTL" enable "$DOMAIN/$label" >/dev/null 2>&1 || { print -u2 -- "AU new plist enable failed: $label"; exit 1; }
  print -r -- "installed missing AU plist: $label"
done

# Upgrade legacy AU evening plist schedule (e.g. 22:00 -> 22:30) from template.
evening_template="$AU_SCRIPT_DIR/launchd/$AU_EVENING_LABEL.plist.template"
evening_dest="$AGENTS_DIR/$AU_EVENING_LABEL.plist"
if [ -f "$evening_dest" ] && [ -f "$evening_template" ] && ! label_paused "$AU_EVENING_LABEL"; then
  evening_tmp="$(mktemp "${evening_dest}.upgrade.XXXXXX")"
  evening_status="$(/usr/bin/python3 - "$evening_dest" "$evening_template" "$evening_tmp" <<'PY'
import plistlib, sys
from pathlib import Path

dest_path, template_path, tmp_path = map(Path, sys.argv[1:4])
with dest_path.open("rb") as fh:
    existing = plistlib.load(fh)
with template_path.open("rb") as fh:
    template = plistlib.load(fh)
expected = template.get("StartCalendarInterval")
current = existing.get("StartCalendarInterval")
if current == expected:
    print("unchanged")
    raise SystemExit(0)
existing["StartCalendarInterval"] = expected
with tmp_path.open("wb") as fh:
    plistlib.dump(existing, fh)
print(f"updated:{current}->{expected}")
PY
)"
  if [[ "$evening_status" == updated:* ]]; then
    cp -p "$evening_dest" "$SNAPSHOT/$AU_EVENING_LABEL.plist"
    chmod 644 "$evening_tmp"
    mv -f -- "$evening_tmp" "$evening_dest"
    AU_UPDATED_EVENING_PLIST=1
    "$LAUNCHCTL" bootout "$DOMAIN/$AU_EVENING_LABEL" >/dev/null 2>&1 || true
    bootstrap_label "$AU_EVENING_LABEL" "$evening_dest" || { print -u2 -- "AU evening plist bootstrap failed: $AU_EVENING_LABEL"; exit 1; }
    "$LAUNCHCTL" enable "$DOMAIN/$AU_EVENING_LABEL" >/dev/null 2>&1 || { print -u2 -- "AU evening plist enable failed: $AU_EVENING_LABEL"; exit 1; }
    print -r -- "updated AU evening plist schedule: $AU_EVENING_LABEL (${evening_status#updated:})"
  else
    rm -f -- "$evening_tmp"
  fi
fi

print -r -- "runtime cutover stage: HKJC installer"
/bin/bash "$PROJECT_ROOT/.agents/skills/hkjc_racing/hkjc_daily_auto/install_macos_launchd.sh"
print -r -- "runtime cutover stage: NBA installer"
/bin/bash "$PROJECT_ROOT/.agents/skills/nba/nba_daily_auto/install_macos_launchd.sh"
print -r -- "runtime cutover stage: Tennis installer"
# Tennis jobs all run scripts/tennis_daily_schedule.py (night = --night) except
# recovery and preclose; see tennis-wong-choi/README.md.
WC_TENNIS_RUNTIME_ROOT="$TENNIS_RUNTIME_ROOT" \
  TENNIS_PYTHON_BIN="$TENNIS_PYTHON_BIN" \
  TENNIS_LOG_DIR="$TENNIS_RUNTIME_ROOT/data/logs" \
  TENNIS_ANALYSIS_OUTPUT_ROOT="${TENNIS_ANALYSIS_OUTPUT_ROOT:-$HOME/WongChoiData/Wong Choi Tennis Analysis}" \
  /bin/zsh "$PROJECT_ROOT/tennis-wong-choi/scripts/install_macos_launchd.sh"
print -r -- "runtime cutover stage: Central installer"
INSTALL_RESEARCH=1
if research_paused; then
  INSTALL_RESEARCH=0
  print -r -- "research-review paused (paused-launchd marker); keeping it uninstalled"
  "$LAUNCHCTL" bootout "$DOMAIN/$RESEARCH_LABEL" >/dev/null 2>&1 || true
  rm -f -- "$AGENTS_DIR/$RESEARCH_LABEL.plist"
fi
WC_INSTALL_RESEARCH_REVIEW="$INSTALL_RESEARCH" \
  WC_LAUNCH_AGENTS_DIR="$AGENTS_DIR" WC_LAUNCHCTL_BIN="$LAUNCHCTL" \
  /bin/zsh "$PROJECT_ROOT/.agents/skills/central_wong_choi/install_macos_launchd.sh"
print -r -- "runtime cutover stage: calendar verification"
if [ "$INSTALL_RESEARCH" = "1" ]; then
  /usr/bin/python3 "$PROJECT_ROOT/.agents/skills/central_wong_choi/scripts/verify_research_calendar.py" \
    --template "$PROJECT_ROOT/.agents/skills/central_wong_choi/launchd/$RESEARCH_LABEL.plist.template" \
    --installed "$AGENTS_DIR/$RESEARCH_LABEL.plist"
else
  print -r -- "research calendar verification skipped: research-review paused"
fi
print -r -- "runtime cutover stage: loaded runtime verification"
status_runtime

COMPLETED=1
print -r -- "production runtime cutover verified: AU/HKJC/NBA/Tennis/Central aligned"
