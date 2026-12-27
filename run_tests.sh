#!/usr/bin/env bash
# Run every Wong Choi test suite — macOS / Linux / Git Bash / WSL.
#
#   ./run_tests.sh
#
# WHY each suite still gets its OWN python process:
# The module-name collision that used to make this MANDATORY is gone — the
# engines are now packages (`au_racing_engine` / `hkjc_racing_engine`), so both
# can be imported side by side in one interpreter. Separate processes are kept
# because the suites still differ in working directory and in the sys.path
# entries their non-engine helpers rely on, and because one suite crashing
# should not take the others' results with it.
set -uo pipefail
cd "$(dirname "$0")"
REPO_ROOT="$(pwd)"

if [ -d .venv ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

PY="${PYTHON_BIN:-python3}"
FAILED=()
PASSED=()
PYTEST_DURATIONS=(--durations=5)
if [ "${WC_TESTS_PROFILE:-}" = "1" ]; then
  PYTEST_DURATIONS=(--durations=0 --durations-min=0)
fi

# The byte/path guards visit every ancestor on every read. macOS's default
# /var/folders/.../T/pytest-of-... hierarchy adds substantial repeated path work.
# Use a short, unique base without changing any fixture size or safety check.
# Respect explicitly configured/external scratch locations.
TEST_TEMP_PARENT="${WC_TEST_TMPDIR:-${TMPDIR:-/tmp}}"
if [ "$(uname -s)" = "Darwin" ] && [ -z "${WC_TEST_TMPDIR:-}" ]; then
  case "$TEST_TEMP_PARENT" in
    /var/folders/*|/private/var/folders/*|/tmp) TEST_TEMP_PARENT=/private/tmp ;;
  esac
fi
TEST_TEMP_PARENT="$(cd "$TEST_TEMP_PARENT" && pwd -P)" || exit 1
# 失敗或者被中斷嘅 run 會留低 wct.*（見 cleanup_test_temp），之前冇人清：
# 2026-11-01 搵到 134 份、2.6GB，一日加 60 幾份。2026-12-23 半日又積到 4GB，所以改做 6 個鐘
# （全套約 40 分鐘，6 個鐘冇郁過嘅一定唔係跑緊嗰個）；通過咗嗰套即刻刪。
# 唔好用 pytest 嘅 tmp_path_retention_policy：佢喺 monkeypatch 仲生效時刪檔，會令假 os.scandir 嘅測試出錯。
find "$TEST_TEMP_PARENT" -maxdepth 1 -type d -name 'wct.*' -mmin +360 -exec rm -rf {} + 2>/dev/null
TEST_TEMP_ROOT="$(mktemp -d "$TEST_TEMP_PARENT/wct.XXXXXX")" || exit 1
TEST_SUITE_NUMBER=0
HEAVY_PID=""
FRONT_PID=""
tree_pids() {
  local child children rc
  echo "$1"
  # pgrep 冇子程序會回 1（正常）；2 以上係真錯誤，要講出嚟，唔可以當冇子程序靜靜漏收。
  children="$(pgrep -P "$1")"; rc=$?
  [ "$rc" -gt 1 ] && echo "!! pgrep -P $1 失敗（exit ${rc}），子程序可能收唔齊" >&2
  for child in $children; do tree_pids "$child"; done
}
# 前景套件都放背景再 wait：bash 等前景程序期間唔會執行 TERM trap，停唔到。
run_front() {
  "$@" &
  FRONT_PID=$!
  wait "$FRONT_PID"
  local rc=$?
  FRONT_PID=""
  return $rc
}
cleanup_test_temp() {
  local exit_status=$?
  # 中途停咗：前景同背景兩棵程序樹一齊收，5 秒後仲喺度就 KILL。唔開新 process group，咁發佈閘 killpg 先收得齊。
  local pids="" pid n=0
  [ -n "$FRONT_PID" ] && pids="$(tree_pids "$FRONT_PID")"
  [ -n "$HEAVY_PID" ] && pids="$pids $(tree_pids "$HEAVY_PID")"
  if [ -n "${pids// /}" ]; then
    for pid in $pids; do kill "$pid" 2>/dev/null; done
    while [ $n -lt 50 ]; do
      n=$((n + 1))
      for pid in $pids; do kill -0 "$pid" 2>/dev/null && { sleep 0.1; continue 2; }; done
      break
    done
    for pid in $pids; do kill -9 "$pid" 2>/dev/null; done
    wait 2>/dev/null
  fi
  if [ "$exit_status" -eq 0 ] && [ "${#FAILED[@]}" -eq 0 ]; then
    rm -rf "$TEST_TEMP_ROOT"
  else
    echo "Failed test artifacts retained: $TEST_TEMP_ROOT"
  fi
}
trap cleanup_test_temp EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

suite_command() {
  cd "$1" && shift && exec "$PY" -m pytest "$@"
}

run_suite() {
  local label="$1" workdir="$2"
  shift 2
  local started=$SECONDS
  TEST_SUITE_NUMBER=$((TEST_SUITE_NUMBER + 1))
  echo ""
  echo "=============================================================="
  echo "  $label"
  echo "=============================================================="
  if run_front suite_command "$workdir" "$@" -q -p no:cacheprovider "${PYTEST_DURATIONS[@]}" \
        --basetemp="$TEST_TEMP_ROOT/$TEST_SUITE_NUMBER"; then
    PASSED+=("$label")
    rm -rf "${TEST_TEMP_ROOT:?}/$TEST_SUITE_NUMBER"
  else
    FAILED+=("$label")
  fi
  echo "  ⏱ $label: $((SECONDS - started))s"
}

# 最重嗰批（research-review＋安裝器）只喺相關 code 有改、或者 24 小時未全跑過先跑；
# 判斷唔到（或者冇咗支腳本）一律跑。強制全跑：WC_HEAVY_TESTS=always。
# 佢自己佔 15 分鐘而且大部分時間喺度等，所以由頭放背景同其他套件一齊跑（12-23），最尾先收結果；
# 要逐套跑：WC_TESTS_SERIAL=1。
HEAVY=.agents/skills/shared_wong_choi/tests
HEAVY_SCOPE=.agents/scripts/heavy_test_scope.py
heavy_decision="run：冇判斷腳本"
if [ -f "$HEAVY_SCOPE" ]; then
  heavy_decision="$("$PY" "$HEAVY_SCOPE")" || heavy_decision="run：判斷腳本失敗"
fi
heavy_suite() {
  local heavy_files=() f list
  # find 部分失敗（例如讀唔到某個目錄）會靜靜少咗測試檔；而普通 suite 已經 ignore 晒呢啲名，
  # 所以搵唔齊／搵唔到就當 heavy 失敗，唔可以照跑一部分當過。
  if ! list="$(find "$HEAVY" -type f \( -name 'test_research_*.py' \
       -o -name 'test_runtime_installer*.py' -o -name 'test_activation_installer_process*.py' \))" \
     || [ -z "$list" ]; then
    echo "!! 搵唔齊 Shared Wong Choi (heavy) 測試檔（${HEAVY}），當失敗"
    FAILED+=("Shared Wong Choi (heavy)")
    return
  fi
  while IFS= read -r f; do heavy_files+=("$f"); done <<< "$list"
  run_suite "Shared Wong Choi (heavy)" "$REPO_ROOT" "${heavy_files[@]}"
}
if [ "${heavy_decision#skip}" = "$heavy_decision" ] && [ -z "${WC_TESTS_SERIAL:-}" ]; then
  ( trap - EXIT TERM INT; HEAVY_PID=""; TEST_SUITE_NUMBER=90; FAILED=(); heavy_suite; [ "${#FAILED[@]}" -eq 0 ] ) \
    > "$TEST_TEMP_ROOT/heavy.log" 2>&1 &
  HEAVY_PID=$!
fi

run_suite "AU Wong Choi"        "$REPO_ROOT" .agents/skills/au_racing/au_wong_choi_auto/tests
# 2026-09-04: same gap as the HKJC side had -- 295 AU tests existed and none of
# them ran in the gate.
run_suite "AU daily auto"       "$REPO_ROOT" .agents/skills/au_racing/au_daily_auto/tests
run_suite "AU racing"           "$REPO_ROOT" .agents/skills/au_racing/tests
run_suite "HKJC Wong Choi"      "$REPO_ROOT" .agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests
# 2026-09-04: these three directories existed but were never in the gate, so a
# broken `test_prerace_writes_evidence_before_dashboard_deploy` sat red on main
# undetected and every test added for the daily automation, the extractor and
# the reflector was running nowhere.
run_suite "HKJC daily auto"     "$REPO_ROOT" .agents/skills/hkjc_racing/hkjc_daily_auto/tests
run_suite "HKJC extractor"      "$REPO_ROOT" .agents/skills/hkjc_racing/hkjc_race_extractor/tests
run_suite "HKJC reflector"      "$REPO_ROOT" .agents/skills/hkjc_racing/hkjc_reflector/tests
run_suite "Shared racing"       "$REPO_ROOT" .agents/skills/shared_racing/tests
run_suite "Shared Wong Choi"   "$REPO_ROOT" "$HEAVY" \
  --ignore-glob='*/test_research_*' --ignore-glob='*/test_runtime_installer*' \
  --ignore-glob='*/test_activation_installer_process*'
# Central's scheduler/calendar/CLI tests must participate in every full gate.
run_suite "Central Wong Choi"  "$REPO_ROOT" .agents/skills/central_wong_choi/tests
run_suite "Race compliance QA"  "$REPO_ROOT" .agents/skills/race_compliance_qa/tests
run_suite "NBA Wong Choi"       "$REPO_ROOT" \
  .agents/skills/nba/nba_engine/tests \
  .agents/skills/nba/nba_wong_choi/tests \
  .agents/skills/nba/nba_daily_auto/tests \
  .agents/skills/nba/nba_reflector/tests
run_suite "Agent scripts"       "$REPO_ROOT" .agents/scripts/tests
run_suite "Dashboard (python)"  "$REPO_ROOT" Horse_Racing_Dashboard/tests Horse_Racing_Dashboard/backend/tests
run_suite "Tennis Wong Choi"    "$REPO_ROOT/tennis-wong-choi" tests

# Dashboard Cloudflare Functions + static template are node:test, not pytest.
if command -v node >/dev/null 2>&1; then
  echo ""
  echo "=============================================================="
  echo "  Dashboard (node)"
  echo "=============================================================="
  node_ok=1
  for t in Horse_Racing_Dashboard/tests/*.mjs; do
    [ -f "$t" ] || continue
    echo "--- $t"
    # Node 24 defaults to a different reporter. Do not infer success from text
    # formatting or discard the diagnostics from a failed assertion.
    if ! run_front node --test-reporter=tap "$t"; then node_ok=0; fi
  done
  if [ "$node_ok" -eq 1 ]; then PASSED+=("Dashboard (node)"); else FAILED+=("Dashboard (node)"); fi
else
  echo "!! node not found — Dashboard (node) suite cannot run"
  FAILED+=("Dashboard (node)")
fi

case "$heavy_decision" in
  skip*) echo ""; echo "⏭ Shared Wong Choi (heavy) 跳過 — $heavy_decision" ;;
  *)
    echo ""; echo "Shared Wong Choi (heavy) — $heavy_decision"
    failed_before=${#FAILED[@]}
    if [ -n "$HEAVY_PID" ]; then
      if wait "$HEAVY_PID"; then PASSED+=("Shared Wong Choi (heavy)"); else FAILED+=("Shared Wong Choi (heavy)"); fi
      HEAVY_PID=""
      cat "$TEST_TEMP_ROOT/heavy.log"
    else
      heavy_suite
    fi
    if [ "${#FAILED[@]}" -eq "$failed_before" ] && [ -f "$HEAVY_SCOPE" ]; then "$PY" "$HEAVY_SCOPE" --record-pass; fi
    ;;
esac

echo ""
echo "=============================================================="
echo "  SUMMARY"
echo "=============================================================="
for s in "${PASSED[@]:-}"; do [ -n "$s" ] && echo "  PASS  $s"; done
for s in "${FAILED[@]:-}"; do [ -n "$s" ] && echo "  FAIL  $s"; done

if [ "${#FAILED[@]}" -gt 0 ]; then
  echo ""
  echo "${#FAILED[@]} suite(s) failed."
  exit 1
fi
echo ""
echo "All suites passed."
