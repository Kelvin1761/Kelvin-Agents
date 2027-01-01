#!/usr/bin/env bash
# 全 Wong Choi 營運健康檢查 —— 唔係查 code，係查「今日啲嘢有冇正常運作」。
#
#   ./健康.sh          睇晒四個 Wong Choi + 排程 + 磁碟
#   ./健康.sh --tg     順便推去 Telegram
#
# 同 ./檢查.sh 嘅分別：
#   檢查.sh  = code 有冇壞（ruff、golden、合約、單元測試）—— 交嘢之前跑
#   健康.sh  = 資料同自動化有冇斷（覆蓋率、時效、排程退出碼）—— 定期跑
set -uo pipefail
cd "$(dirname "$0")"
PY="${PYTHON_BIN:-python3}"
export PYTHONDONTWRITEBYTECODE=1
TG=0; [ "${1:-}" = "--tg" ] && TG=1

OUT=$(mktemp)
exec 3>&1
exec >"$OUT" 2>&1
cleanup_output(){
  rc=$?
  trap - EXIT
  cat "$OUT" >&3 2>/dev/null || true
  rm -f "$OUT"
  exit "$rc"
}
trap cleanup_output EXIT

hdr(){ printf '\n\033[1m── %s\033[0m\n' "$1"; }
ok(){  printf '  \033[32m✅\033[0m %s\n' "$1"; }
warn(){ printf '  \033[33m⚠️ \033[0m %s\n' "$1"; }
bad(){ printf '  \033[31m❌\033[0m %s\n' "$1"; }

PROBLEMS=0
note_bad(){ bad "$1"; PROBLEMS=$((PROBLEMS+1)); }

echo "Wong Choi 健康檢查  $(date '+%Y-%m-%d %H:%M')"

hdr "自動維修 shadow（只記錄）"
"$PY" .agents/scripts/self_repair_shadow.py summary || warn "shadow 帳讀取失敗"

# ── 磁碟 ──────────────────────────────────────────────────────────────────
hdr "磁碟"
FREE_G=$(df -g / | tail -1 | awk '{print $4}')
if   [ "$FREE_G" -lt 20 ]; then note_bad "內置碟只剩 ${FREE_G}GB —— 停止重型research/backfill，先做verified archive"
elif [ "$FREE_G" -lt 30 ]; then warn "內置碟剩 ${FREE_G}GB（低過中央旺財30GB HOT floor）"
else ok "內置碟剩 ${FREE_G}GB"; fi
if df -g | grep -q "Kelvin Hardisk"; then
  ok "外置碟已掛載（$(df -h | grep 'Kelvin Hardisk' | awk '{print $4}') 可用）"
else
  warn "外置碟未掛載 —— 封存／ML 資料攞唔到（唔影響每日流程）"
fi
# Probe on the data volume and read the last nightly compression summaries.
COMPRESS_STATUS=$("$PY" - <<'PYEOF'
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".agents/scripts")
import compress_data_root as c
root = Path.home() / "WongChoiData"
try:
    with tempfile.TemporaryDirectory(prefix=".compress-probe-", dir=root) as tmp:
        if not c.aa_compresses(Path(tmp)):
            print("bad\taa 壓縮 probe 失敗")
            raise SystemExit
except OSError as exc:
    print(f"bad\taa 壓縮 probe 失敗：{exc}")
    raise SystemExit
log = Path(os.environ.get("WC_SCHEDULER_ROOT", "/Users/imac/wongchoi-scheduler")) / ".agents/skills/central_wong_choi/scripts/logs/central-durability.out"
try:
    rows = []
    for line in log.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
            if isinstance(row, dict) and "root" in row and ("compressed" in row or "skipped" in row or "failed" in row):
                rows.append(row)
        except ValueError:
            pass
    if not rows:
        print("warn\taa probe 正常；未有壓縮紀錄")
    else:
        latest = {}
        for row in rows:
            latest[row["root"]] = row
        latest = {k: v for k, v in latest.items() if Path(k).expanduser().resolve() == root.resolve()}
        failures = [r for r in latest.values() if r.get("skipped") or r.get("failed")]
        if not latest:
            print("warn\taa probe 正常；資料根未有壓縮紀錄")
            raise SystemExit
        changed = [r for r in latest.values() if r.get("changed")]
        if failures:
            row = failures[0]
            print(f"bad\t上次壓縮失敗 {row['root']} {row.get('timestamp', '時間未知')}：{row.get('skipped') or row.get('failed')}")
        elif changed:
            row = changed[0]
            print(f"warn\t上次壓縮途中有 {row['changed']} 個檔被改寫（換檔前後偵測到；換檔後先改嘅可能被覆蓋，要核對，見 compress_data_root.py 殘餘競態）{row.get('timestamp', '時間未知')}")
        else:
            count = sum(r["compressed"] for r in latest.values())
            saved = sum(r.get("bytes_before", 0) - r.get("bytes_after", 0) for r in latest.values())
            print(f"ok\taa probe 正常；資料根上次 {next(iter(latest.values())).get('timestamp', '時間未知')} 壓縮 {count} 檔，節省 {saved / 2**20:.1f} MiB")
except OSError:
    print("warn\taa probe 正常；讀唔到 durability 壓縮紀錄")
PYEOF
)
case "$COMPRESS_STATUS" in
  ok*) ok "${COMPRESS_STATUS#*	}" ;;
  warn*) warn "${COMPRESS_STATUS#*	}" ;;
  *) note_bad "${COMPRESS_STATUS#*	}" ;;
esac
# 舊場次快照搬咗去外置碟（offload_prediction_snapshots.py）：每個標記都要搵到齊件副本。
OFFLOAD_JSON=$("$PY" .agents/scripts/offload_prediction_snapshots.py --verify 2>/dev/null || true)
OFFLOAD_MSG=$("$PY" - "$OFFLOAD_JSON" "$(df -g | grep -c 'Kelvin Hardisk' || true)" <<'PYEOF'
import json, sys
try:
    payload = json.loads(sys.argv[1])
except (IndexError, ValueError):
    print("warn\t外置碟快照核對跑唔到"); raise SystemExit
n, problems, mounted = payload["offloaded_meetings"], payload["problems"], sys.argv[2] != "0"
if not n:
    raise SystemExit
if not mounted:
    print(f"warn\t{n} 個舊場次快照喺外置碟 —— 未掛載期間 window review／舊場次覆盤會明確報錯停低")
elif problems:
    print(f"bad\t外置碟快照有 {len(problems)} 個場次唔齊：{problems[0]}")
else:
    print(f"ok\t{n} 個舊場次快照喺外置碟，全部對得上")
PYEOF
)
case "$OFFLOAD_MSG" in
  ok*)   ok "${OFFLOAD_MSG#*	}" ;;
  warn*) warn "${OFFLOAD_MSG#*	}" ;;
  bad*)  note_bad "${OFFLOAD_MSG#*	}" ;;
esac
STORAGE_JSON=$(WC_RESEARCH_REPO_ROOT="${WC_RESEARCH_REPO_ROOT:-/Users/imac/Antigravity-repo}" \
  "$PY" .agents/skills/central_wong_choi/scripts/central_wong_choi.py \
  storage --scan --json 2>/dev/null || true)
"$PY" - "$STORAGE_JSON" <<'PYEOF'
import json, sys
try:
    payload = json.loads(sys.argv[1])
except (IndexError, ValueError):
    print("  ⚠️  中央storage inventory unavailable")
    raise SystemExit
items = {item.get("name"): item for item in payload.get("inventory") or []}
for name, label in (
    ("tennis_db_backups", "Tennis DB snapshots"),
    ("au_archive", "AU archive"),
    ("hkjc_archive", "HKJC archive"),
):
    value = (items.get(name) or {}).get("gib")
    if value is not None:
        print(f"      {label}: {value:.2f} GiB")
cold = ((payload.get("tiers") or {}).get("cold") or {})
d1 = ((payload.get("backups") or {}).get("dashboard_d1") or {})
catalog_cold = ((payload.get("backups") or {}).get("catalog_artifacts") or {})
if d1.get("status") == "no_data":
    print("  ⚠️  Dashboard D1未有verified backup")
elif d1.get("status") != "ok":
    print(f"  ⚠️  Dashboard D1 backup：{d1.get('status')}，age={d1.get('age_hours', 'N/A')}h，WARM={d1.get('warm_verified')}")
else:
    print(f"  ✅ Dashboard D1 backup：age={d1.get('age_hours')}h，WARM verified")
if catalog_cold.get("status") == "ok":
    providers = ",".join(catalog_cold.get("providers") or []) or "unknown"
    print(f"  ✅ Artifact COLD：{catalog_cold.get('verified_artifacts')}/{catalog_cold.get('known_artifacts')} verified via {providers}")
elif catalog_cold.get("known_artifacts"):
    print(f"  ⚠️  Artifact COLD：{catalog_cold.get('verified_artifacts')}/{catalog_cold.get('known_artifacts')} verified")
if not cold.get("configured") and catalog_cold.get("status") != "ok":
    if catalog_cold.get("verified_artifacts"):
        print(f"  ⚠️  COLD 尚欠 {catalog_cold.get('unverified_artifacts', '?')} 份 artifact 第二副本驗證；已驗證副本有效，未齊嗰份唔可以刪本機原件")
    else:
        print("  ⚠️  COLD Drive root未設定，亦未有provider第二副本驗證；唔可以批准刪本機原件")
elif cold.get("configured") and cold.get("status") != "available":
    print(f"  ⚠️  COLD Drive不可用：{cold.get('error') or 'unknown'}")
PYEOF

# ── 排程 ──────────────────────────────────────────────────────────────────
hdr "自動化排程"
CONTROL_STATE_ROOT="${WONGCHOI_CONTROL_STATE_ROOT:-$HOME/WongChoiData/WongChoiControl}"
# launchd only keeps one exit code.  A later authenticated control-plane
# recovery does not rewrite that historical value, so treating it as the
# current state produces a false alarm after the system has already healed.
# Resolve today's latest terminal attempt for each Tennis mode once, then use
# it only when launchd's own last exit was non-zero.
TENNIS_RECOVERED_MODES=$("$PY" - "$CONTROL_STATE_ROOT" "$(date '+%Y-%m-%d')" <<'PYEOF'
import json
import sys
from datetime import datetime
from pathlib import Path

root = Path(sys.argv[1]) / "runs" / "tennis" / sys.argv[2]
for mode in ("card", "daily"):
    latest = None
    for path in (root / mode).glob("*/attempt-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            completed = datetime.fromisoformat(
                str(payload.get("completed_at") or "").replace("Z", "+00:00")
            )
        except (OSError, ValueError, TypeError):
            continue
        if latest is None or completed > latest[0]:
            latest = (completed, str(payload.get("state") or ""))
    if latest and latest[1] in {"succeeded", "dormant"}:
        print(mode)
PYEOF
)
# 下面淨係遍歷「仲喺度」嘅 plist，所以先由應裝清單反查邊個唔見咗（paused-launchd 有標記嘅唔計）。
if missing_plists=$("$PY" .agents/skills/shared_wong_choi/runtime_launchd.py --missing); then
  while IFS= read -r lbl; do
    [ -z "$lbl" ] || note_bad "${lbl#com.antigravity.} 必要排程嘅 plist 唔見咗（要人手核實裝返；刻意停就放入 paused-launchd）"
  done <<< "$missing_plists"
else
  note_bad "必要排程清單讀唔到"
fi
for f in "$HOME"/Library/LaunchAgents/com.antigravity.*.plist; do
  [ -e "$f" ] || continue
  lbl=$(basename "$f" .plist)
  short=${lbl#com.antigravity.}
  detail=$(launchctl print "gui/$(id -u)/$lbl" 2>/dev/null || true)
  if [ -z "$detail" ]; then
    note_bad "$short 冇載入 launchd"
  elif echo "$detail" | grep -q "(never exited)"; then
    ok "${short}（已載入，未到首次執行時間）"
  else
    st=$(echo "$detail" | sed -n 's/^[[:space:]]*last exit code = //p' | head -1)
    # 系統升級第 4 項（2026-11-25）：有登記輸出嘅 job 睇「輸出新唔新鮮、最新 run 有冇寫住失敗」，
    # 唔信退出碼 —— 舊退出碼自癒咗都照嗌，而靜靜冇輸出嘅 job 退出碼可以係 0。
    if ! fresh_line=$("$PY" .agents/scripts/job_freshness.py --classify "$short" "${st:-0}"); then
      note_bad "$short 輸出新鮮度檢查中斷"
      continue
    fi
    case "$fresh_line" in
      ok$'\t'?*|warn$'\t'?*|bad$'\t'?*) ;;
      *) note_bad "$short 輸出新鮮度檢查冇有效結果"; continue ;;
    esac
    fresh_level=${fresh_line%%$'\t'*}
    fresh_msg=${fresh_line#*$'\t'}
    if [ "$fresh_level" != ok ] || [ "$fresh_msg" != "$short" ]; then
      case "$fresh_level" in
        ok) ok "$fresh_msg" ;;
        bad) note_bad "$fresh_msg" ;;
        *) warn "$fresh_msg" ;;
      esac
      continue
    fi
    case "${st:-0}" in
      0) ok "$short" ;;
      *)
        repaired_mode=""
        case "$short" in
          tennis-wong-choi.card|tennis-wong-choi.recovery) repaired_mode="card" ;;
          tennis-wong-choi.daily) repaired_mode="daily" ;;
        esac
        if [ -n "$repaired_mode" ] \
          && printf '%s\n' "$TENNIS_RECOVERED_MODES" | grep -qx "$repaired_mode"; then
          ok "${short}（較新 control-plane 復原已成功；舊退出碼 ${st} 已解除）"
        else
          warn "$short 上次退出碼 ${st}（睇下面詳情）"
        fi
        ;;
    esac
  fi
done
# 上面只睇「已安裝」嘅 plist；必要嘅獨立 job 冇咗 plist 就完全唔會出現，要逐個點名核。
REQ_AUX=$("$PY" - <<'PYAUX'
import sys
sys.path.insert(0, ".agents/skills/shared_wong_choi")
from runtime_launchd import required_auxiliary_status
for item in required_auxiliary_status():
    if item["status"] in ("missing", "invalid"):
        print(f"{item['label'].removeprefix('com.antigravity.')}\t{item['status']}")
PYAUX
) || REQ_AUX="必要排程清單"$'\t'"check_failed"
while IFS=$'\t' read -r req_label req_status; do
  [ -n "$req_label" ] || continue
  case "$req_status" in
    missing) note_bad "$req_label 必要排程冇安裝（LaunchAgents 冇 plist）" ;;
    invalid) note_bad "$req_label plist 讀唔到" ;;
    *) note_bad "$req_label 檢查失敗" ;;
  esac
done <<< "$REQ_AUX"

# Benter is a step inside the AU evening job, not a launchd label.
benter_fresh=$($PY .agents/scripts/job_freshness.py --classify au-wong-choi.benter-stage2 0)
benter_level=${benter_fresh%%$'\t'*}
benter_message=${benter_fresh#*$'\t'}
case "$benter_level" in
  ok) ok "$benter_message" ;;
  bad) note_bad "$benter_message" ;;
  *) warn "$benter_message" ;;
esac
# Benter 係 postrace 子步驟，冇獨立 plist，必須另外檢查。
fresh_line=$("$PY" .agents/scripts/job_freshness.py --classify hkjc-wong-choi.benter-stage2 0 2>/dev/null || true)
case "${fresh_line%%$'\t'*}" in
  ok) ok "${fresh_line#*$'\t'}" ;;
  bad) note_bad "${fresh_line#*$'\t'}" ;;
  warn) warn "${fresh_line#*$'\t'}" ;;
  *) warn "HKJC Benter shadow 健康檢查失敗" ;;
esac

# ── 每個 Wong Choi 嘅資料時效 ─────────────────────────────────────────────
hdr "資料時效"
"$PY" - <<'PYEOF'
import os, sys, glob, json, sqlite3, time
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.getcwd())

def age_days(ts):
    return (time.time() - ts) / 86400

def newest(pattern):
    files = glob.glob(pattern)
    return max((os.path.getmtime(f) for f in files), default=None)

try:
    from wongchoi_paths import AU_RACING, HK_RACING
except Exception as exc:
    print(f"  ❌ 讀唔到路徑設定：{exc}"); raise SystemExit

# AU: meetings are near-daily, so a multi-day gap is a real outage.
sys.path.insert(0, os.path.join(os.getcwd(), ".agents/skills/shared_racing/scripts"))
from corpus_paths import meeting_dirs   # noqa: E402  (Archive/ holds half the corpus)

for label, root, stale_days in (("AU", AU_RACING, 3), ("HKJC", HK_RACING, 21)):
    try:
        meetings = [d.name for d in sorted(meeting_dirs(root), key=lambda p: p.name)]
    except OSError as exc:
        print(f"  ❌ {label} 資料根目錄讀唔到：{exc.__class__.__name__}"); continue
    if not meetings:
        print(f"  ❌ {label} 一個場次都冇"); continue
    last = meetings[-1]
    last_dir = next((d for d in meeting_dirs(root) if d.name == last), None)
    scored = len(glob.glob(os.path.join(str(last_dir), "Race_*_Logic.json"))) if last_dir else 0
    try:
        d = datetime.strptime(last[:10], "%Y-%m-%d")
        gap = (datetime.now() - d).days
    except ValueError:
        gap = None
    mark = "✅" if (gap is not None and gap <= stale_days) else "⚠️ "
    print(f"  {mark} {label}: 最新場次 {last}（{gap} 日前），已評分 {scored} 場，"
          f"語料庫共 {len(meetings)} 個場次")

# Tennis: the DB is written every day, so its mtime IS the liveness signal.
# Tennis only exists in the main repo — this script also runs from the AU
# scheduler worktree, where a relative path would wrongly report it missing.
db = next((c for c in ("tennis-wong-choi/tennis_wc.db",
                       "/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db")
           if os.path.exists(c)), None)
if db:
    a = age_days(os.path.getmtime(db))
    mark = "✅" if a < 2 else "⚠️ "
    size = os.path.getsize(db) / 1073741824
    print(f"  {mark} Tennis: DB {size:.2f}GB，{a:.1f} 日前寫過")
else:
    print("  ⚠️  Tennis: 呢個 checkout 冇 tennis_wc.db（Tennis 只住喺主 repo）")

# NBA off-season `dormant` is healthy. In season the immutable snapshot and
# reflector ledger are separate liveness/evidence signals.
try:  # shadow ledger health must never break the NBA section
    sys.path.insert(0, os.path.join(os.getcwd(), ".agents/skills/nba/nba_daily_auto"))
    from nba_market_ledger import read_root as nba_ledger_read_root
    from nba_slips_health import summary as nba_slips_health
    for line in nba_slips_health(nba_ledger_read_root()):
        print(f"  {line}")
except Exception as exc:  # noqa: BLE001
    print(f"  ⚠️ NBA 注單 shadow：健康檢查讀唔到（{type(exc).__name__}）")

nba_runs = []
for root in ("/Users/imac/wongchoi-scheduler/.agents/skills/nba/nba_daily_auto/logs",
             ".agents/skills/nba/nba_daily_auto/logs",
             "/Users/imac/Antigravity-repo/.agents/skills/nba/nba_daily_auto/logs"):
    nba_runs.extend(glob.glob(os.path.join(root, "run-*.json")))
    if nba_runs:
        break  # Prefer the producer's logs over copied/legacy checkout logs.
if nba_runs:
    latest = max(set(nba_runs), key=os.path.getmtime)
    try:
        payload = json.load(open(latest, encoding="utf-8"))
        a = age_days(os.path.getmtime(latest))
        status = payload.get("status") or "unknown"
        target = payload.get("target_date") or "?"
        sys.path.insert(0, os.path.join(os.getcwd(), ".agents/skills"))
        from shared_wong_choi.contracts import normalize_run_state, RunState
        try:
            healthy = normalize_run_state(status) in {RunState.SUCCEEDED, RunState.DORMANT}
        except ValueError:
            healthy = False
        mark = "✅" if healthy and a < 2 else "⚠️ "
        print(f"  {mark} NBA: 最新排程 {target} / {status}（{a:.1f} 日前）")
    except (OSError, ValueError) as exc:
        print(f"  ⚠️  NBA: 最新 run log 讀唔到（{exc.__class__.__name__}）")
else:
    print("  ⚠️  NBA: 未有 daily automation run log")

# Rolling probability reliability (written by the NBA postgame run). A stale or
# alerting file is a signal; "insufficient_n" is honest, not healthy.
nba_rel = os.path.expanduser("~/WongChoiData/NBA_Market_Eval/reports/reliability_latest.json")
if os.path.exists(nba_rel):
    try:
        rel = json.load(open(nba_rel, encoding="utf-8"))
        a = age_days(os.path.getmtime(nba_rel))
        o, h = rel.get("overall") or {}, rel.get("high_band") or {}
        if rel.get("status") == "alert":
            print(f"  ⚠️  NBA 校準警報：近 {rel.get('window_days')} 日預測 {o.get('mean_p')} / 實際 {o.get('hit_rate')}；"
                  f"p≥80% 區 {h.get('mean_p')} / {h.get('hit_rate')}（{h.get('n')} 腿）。先查數據管線再考慮模型")
        elif rel.get("status") == "insufficient_n":
            print(f"  ➖ NBA 校準：樣本未夠（{o.get('n')} 腿 < {rel.get('min_settled')}），暫時只記錄")
        else:
            mark = "✅" if a < 3 else "⚠️ "
            print(f"  {mark} NBA 校準：近 {rel.get('window_days')} 日預測 {o.get('mean_p')} / 實際 {o.get('hit_rate')}（{a:.1f} 日前更新）")
    except (OSError, ValueError) as exc:
        print(f"  ⚠️  NBA 校準檔讀唔到（{exc.__class__.__name__}）")
else:
    print("  ➖ NBA 校準：未有 reliability_latest.json（賽後 run 未寫過）")

nba_db = next((candidate for candidate in (
    os.path.expanduser("~/WongChoiData/NBA/nba_reflector.db"),
    "nba_reflector.db",
    "/Users/imac/Antigravity-repo/nba_reflector.db",
) if os.path.exists(candidate)), None)
if nba_db:
    try:
        conn = sqlite3.connect(f"file:{nba_db}?mode=ro", uri=True)
        settled = conn.execute(
            "SELECT COUNT(*) FROM reflector_legs WHERE cleared IS NOT NULL"
        ).fetchone()[0]
        total = conn.execute("SELECT COUNT(*) FROM reflector_legs").fetchone()[0]
        conn.close()
        print(f"  ✅ NBA evidence ledger: {total} legs / {settled} settled")
    except (sqlite3.Error, OSError) as exc:
        print(f"  ⚠️  NBA evidence ledger 讀唔到（{exc.__class__.__name__}）")
else:
    print("  ⚠️  NBA evidence ledger 尚未建立（新季第一個 postgame 後產生）")
PYEOF

# Check real outputs independently of the producer's success log.
hdr "AU 今日實物品質（包括 live dashboard 賠率）"
if "$PY" - <<'PYODDS'
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(".agents/skills/au_racing/au_daily_auto").resolve()))
from au_healthcheck import local_quality_issues, live_odds_issues
issues = local_quality_issues(datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat())
issues += live_odds_issues(datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat())
for issue in issues:
    print("      " + issue)
raise SystemExit(1 if issues else 0)
PYODDS
then ok "本機輸出同 live dashboard 賠率檢查通過"
else note_bad "AU 實物品質未過；唔可以由 run 成功推斷資料齊全"; fi

hdr "四線最近 run（獨立於 30日平均）"
CENTRAL_STATUS=$("$PY" .agents/skills/central_wong_choi/scripts/central_wong_choi.py status --json 2>/dev/null)
if "$PY" - "$CENTRAL_STATUS" <<'PYRUNS'
import json, sys
try:
    payload = json.loads(sys.argv[1])
except (ValueError, IndexError):
    print("      Central status unavailable")
    raise SystemExit(1)
failed = False
for name in ("au", "hkjc", "tennis", "nba"):
    run = ((payload.get("domains") or {}).get(name) or {}).get("latest_run") or {}
    state = run.get("state") or "unknown"
    bad = state not in {"succeeded", "dormant", "running"} or bool(run.get("errors"))
    bad = bad or (state == "running" and run.get("lifecycle") != "within_timeout")
    failed = failed or bad
    print(f"      {name.upper()}: {state} · {run.get('target_date')} · {run.get('lifecycle', 'unknown')}")
raise SystemExit(1 if failed else 0)
PYRUNS
then ok "四線最近 run 狀態正常"
else note_bad "四線有最近 run 失敗／部分完成／未知，詳見上面"; fi

# ── 數據合約 ─────────────────────────────────────────────────────────────
hdr "數據合約（欄位有冇靜靜變空／變常數）"
for p in au hkjc; do
  P=$(echo "$p" | tr '[:lower:]' '[:upper:]')
  o=$("$PY" .agents/skills/shared_racing/scripts/data_contract.py --platform "$p" --check --limit 60 2>&1)
  s=$?
  if   [ $s -eq 0 ]; then ok "$P $(echo "$o" | grep -E '^樣本' | head -1)"
  elif [ $s -eq 2 ]; then warn "$P 攞唔到語料庫（跳過）"
  else note_bad "$P 有欄位唔合格"; echo "$o" | sed -n '/唔合格/,/^$/p' | sed 's/^/      /'; fi
done

# ── HKJC 賽果庫追加 rows 有冇欄位變空 ──────────────────────────────────────
# 2026-05-13 → 2026-10-25：快照之後追加嘅 rows 一直冇完成時間、檔位、負磅、HorseID，
# 上面嘅數據合約睇 Logic 唔睇賽果庫，所以五個月冇警報。
hdr "HKJC 賽果庫欄位覆蓋"
o=$("$PY" .agents/scripts/build_comprehensive_stats.py --coverage-check 2>&1)
s=$?
if   [ $s -eq 0 ]; then ok "$(echo "$o" | head -1)，冇欄位變空"
elif [ $s -eq 1 ]; then note_bad "HKJC 賽果庫有欄位靜靜變空"; echo "$o" | grep '❌' | sed 's/^/      /'
else warn "HKJC 賽果庫讀唔到（跳過）"; fi

# ── AU 語料有冇新嘅賽後抽場次 ──────────────────────────────────────────────
# EXP-20261015-04：同日賽後抽嘅場次，頁面累積統計（Career/Track/Distance…）已計埋
# 賽果。已知嗰 7 個喺 au_corpus_exclusions.json 排除；呢度捉「新出現、未排除」嗰啲。
hdr "AU 語料賽後抽偵測（頁面累積統計洩漏）"
o=$("$PY" .agents/skills/shared_racing/scripts/corpus_exclusions.py --platform au --check 2>/dev/null)
s=$?
if [ $s -eq 0 ] && [ -n "$o" ]; then ok "$(echo "$o" | sed -n 2p)"
elif [ $s -eq 1 ]; then note_bad "有新嘅賽後抽場次未排除"; echo "$o" | grep -E '未排除|重抽' | sed 's/^/      /'
else warn "AU 語料讀唔到（跳過）"; fi

# ── 欄位健康趨勢 ─────────────────────────────────────────────────────────
# 上面嗰段同一份固定基準比，捉死欄位；呢段逐週記錄、同前 4 週比，捉「慢慢死」，
# 仲睇埋 evidence state 同結果 CSV（上面兩樣都睇唔到）。只警告，唔算 ❌。
# 2026-10-13 第一次跑就量到 live 結果 CSV `Margin` 由 2026-W35 起 0%（healthcheck 嘅
# CORPUS_COLUMNS 唔包 Margin／Time，所以之前冇警報）。
hdr "欄位健康趨勢（逐週，捉慢慢死）"
for p in au hkjc; do
  P=$(echo "$p" | tr '[:lower:]' '[:upper:]')
  if ! "$PY" .agents/skills/shared_racing/scripts/field_health.py --platform "$p" --record >/dev/null 2>&1; then
    warn "$P 記錄唔到（跳過）"; continue
  fi
  o=$("$PY" .agents/skills/shared_racing/scripts/field_health.py --platform "$p" --trend 2>&1)
  if echo "$o" | grep -q '✅'; then
    ok "$(echo "$o" | head -1 | sed 's/^欄位健康趨勢 — //') 冇欄位變差"
    echo "$o" | grep '已知死欄' | sed 's/^/      /'
  else warn "$P 有欄位變差"; echo "$o" | tail -n +2 | sed 's/^/      /'; fi
done

# ── Drive 鏡像同本機一唔一致 ──────────────────────────────────────────────
# 上面「排程日誌」嗰段只答「上次 mirror run 有冇 failed」—— 嗰個永遠答「冇」，
# 因為每次 run 都成功鏡像咗**佢自己嗰批**。但 `step_mirror_reports` 只掃「今次
# 動過嘅場次」，所以舊場次事後被重新評分就永遠唔會再推上 Drive。
# 2026-09-05 實測 AU 有 2,299 個檔（14.2%）落後過正本，最耐 98 日，而當時
# 所有警報都係綠嘅。呢一段係睇實物，唔係睇 log。
hdr "Drive 鏡像 vs 本機正本"
mo=$("$PY" .agents/scripts/mirror_consistency.py --check 2>&1)
ms=$?
echo "$mo" | while IFS=$'\t' read -r tag rest; do
  case "$tag" in
    OK)    ok "$rest" ;;
    DRIFT) ok "$rest" ;;
    SKIP)  warn "$rest" ;;
    STALE) printf '      %s\n' "$rest" ;;
    *)     [ -n "$tag" ] && printf '      %s %s\n' "$tag" "$rest" ;;
  esac
done
if [ $ms -ne 0 ]; then
  note_bad "Drive 鏡像過期或未能完成檢查 —— 先處理上面錯誤；可讀後用 .agents/scripts/mirror_consistency.py --backfill 補數"
fi

# ── 中央30日SLO／evidence provenance ──────────────────────────────────────
hdr "中央旺財 30日 SLO"
SLO_JSON=$("$PY" .agents/skills/central_wong_choi/scripts/central_wong_choi.py \
  slo --json 2>/dev/null)
SLO_RC=$?
if [ "$SLO_RC" -eq 0 ]; then
  ok "四線 run reliability 同 production provenance 達標（冇樣本會標 no_data）"
else
  note_bad "中央30日SLO未達標"
fi
"$PY" - "$SLO_JSON" <<'PYEOF'
import json, sys
try:
    payload = json.loads(sys.argv[1])
except (IndexError, ValueError):
    print("      SLO JSON unavailable")
    raise SystemExit
for name, value in (payload.get("domains") or {}).items():
    ratio = value.get("availability")
    shown = "no_data" if ratio is None else f"{ratio:.1%}"
    print(f"      {name.upper()}: {shown} · {value.get('slots', 0)} slots · {value.get('status')}")
provenance = ((payload.get("evidence") or {}).get("production_provenance") or {})
ratio = provenance.get("ratio")
print("      production provenance: " +
      ("no_data" if ratio is None else f"{ratio:.1%}") +
      f" · {provenance.get('production_decisions', 0)} decisions")
PYEOF

# ── 排程日誌有冇報錯 ─────────────────────────────────────────────────────
hdr "排程日誌（近 3 日嘅錯）"
found=0
LOG_SCAN=$("$PY" - <<'PYEOF'
import glob
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(".agents/scripts").resolve()))
from health_log_scan import recent_errors

roots = (
    Path("/Users/imac/wongchoi-scheduler/.agents/skills/au_racing/au_daily_auto/logs"),
    Path("/Users/imac/wongchoi-scheduler/.agents/skills/hkjc_racing/hkjc_daily_auto/logs"),
    Path("/Users/imac/wongchoi-scheduler/.agents/skills/nba/nba_daily_auto/logs"),
    Path("/Users/imac/Antigravity-repo/tennis-wong-choi/data/logs"),
    Path(".agents/skills/hkjc_racing/hkjc_daily_auto/logs"),
    Path(".agents/skills/nba/nba_daily_auto/logs"),
    Path("tennis-wong-choi/data/logs"),
)
cutoff = datetime.now() - timedelta(days=3)
runs_root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", str(Path.home() / "WongChoiData/WongChoiControl"))) / "runs"

# A successful newer mirror run resolves older best-effort File Provider noise.
mirror_step = None
run_files = sorted(
    glob.glob(str(roots[0] / "run-*.json")),
    key=os.path.getmtime,
    reverse=True,
)
for name in run_files[:30]:
    try:
        payload = json.loads(Path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        continue
    mirror_step = next(
        (step for step in reversed(payload.get("steps") or [])
         if step.get("step") == "mirror" and step.get("status") != "start"),
        None,
    )
    if mirror_step:
        break
mirror_ok = bool(mirror_step and mirror_step.get("status") == "ok")
if mirror_ok:
    print(
        "RECOVERED\tAU Drive mirror 最新 run 正常："
        f"copied {mirror_step.get('copied', 0)} / failed {mirror_step.get('failed', 0)}"
    )

seen_logs = set()
for root in roots:
    if not root.is_dir():
        continue
    files = []
    for pattern in ("*.log", "*.err", "*.out"):
        files.extend(root.glob(pattern))
    for path in sorted(set(files)):
        resolved = path.resolve()
        if resolved in seen_logs:
            continue
        seen_logs.add(resolved)
        if path.name in {"health.out", "health.err"}:
            continue
        try:
            if datetime.fromtimestamp(path.stat().st_mtime) < cutoff:
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        candidates, undated = recent_errors(lines, cutoff, runs_root)
        if undated:
            print(f"UNDATED\t{path.name}\t{undated}")
        errors = []
        for line in candidates:
            lower = line.lower()
            resolved_mirror_noise = mirror_ok and (
                "[mirror]" in lower or "鏡像" in line or "mirror 最近狀態" in line
            )
            if resolved_mirror_noise:
                continue
            errors.append(line)
        if errors:
            print(f"WARN\t{path.name}\t{len(errors)}")
            for line in errors[-2:]:
                print("LINE\t" + line)
PYEOF
)
while IFS=$'\t' read -r kind arg count; do
  case "$kind" in
    RECOVERED) ok "$arg" ;;
    WARN) warn "$arg: $count 行錯誤"; found=1 ;;
    UNDATED) warn "$arg: $count 行錯誤缺執行時間，未計入近三日"; found=1 ;;
    LINE) printf '        %s\n' "$arg" ;;
  esac
done <<< "$LOG_SCAN"
[ "$found" = "0" ] && ok "近 3 日嘅日誌冇 traceback / 權限錯誤 / 排程階段失敗"

# ── Forward 測試總板（系統升級第 5 項，2026-11-25）──────────────────────────
# 四個 domain 各自判同推 Telegram；呢度一個地方睇晒，仲捉「tracker 自己停咗」（總板快照過期）。
hdr "Forward 測試總板（AU／HKJC／NBA／Tennis）"
"$PY" - <<'PYFB'
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("fb", Path(".agents/skills/shared_wong_choi/forward_board.py"))
fb = importlib.util.module_from_spec(spec); spec.loader.exec_module(fb)
b = fb.board()
for line in fb.render(b):
    print("  " + line)
s = fb.summary(b)
print(f"  合共：建議停 {s['stop']}、夠數 {s['ready']}、冇累積 {s['stalled']}、讀唔到 {s['error']}、收集中 {s['collecting']}、已判 {s['decided']}")
missing = [d for d in fb.DOMAINS if b[d]["missing"]]
stale = [d for d in s["stale_domains"] if d not in missing]
if missing:
    print("  缺快照：" + "、".join(d.upper() for d in missing))
if stale:
    print("  過期 tracker：" + "、".join(d.upper() for d in stale))
if s["error"]:
    raise SystemExit(20)
if stale or missing or s["stalled"]:
    raise SystemExit(10)
PYFB
FB_RC=$?
case "$FB_RC" in
  0) ok "forward 總板正常" ;;
  10) warn "forward 總板有 tracker 過期／缺快照／冇累積（睇上面）" ;;
  20) note_bad "forward 總板有 error 項目（睇上面）" ;;
  *) note_bad "forward 總板檢查失敗／崩潰（rc=${FB_RC}）" ;;
esac

# ── Kelvin 批咗但未上線嘅決定（2026-12-24：D2 批咗一日冇人跟）──────────────
hdr "Kelvin 決定跟進"
KDU=$("$PY" .agents/skills/shared_wong_choi/kelvin_decisions.py unshipped 2>&1); KDU_RC=$?
case "$KDU_RC" in
  0) ok "冇批咗超過一日而未上線嘅決定" ;;
  10) printf '%s\n' "$KDU" | sed 's/^/  /'
      warn "有決定批咗超過一日仲未上線（做咗就用 kelvin_decisions.py shipped 標記）" ;;
  *) printf '%s\n' "$KDU" | tail -3 | sed 's/^/  /'; note_bad "決定清單讀唔到（rc=${KDU_RC}）" ;;
esac

# ── 每日數據健康總檢（2026-11-30）────────────────────────────────────────────
# 來源層新鮮度：WTA 官方發球數據 11-06 重建誤剷，25 日冇人知（field_health 只睇欄位由有變冇）。脈搏新鮮而來源過期 = ❌。
hdr "來源新鮮度（每日數據健康總檢）"
DHD=$("$PY" .agents/scripts/data_health_daily.py 2>&1); DHD_RC=$?
if [ "$DHD_RC" -eq 0 ]; then
  printf '%s\n' "$DHD" | sed 's/^/  /'
  ok "所有來源新鮮（或者休季）"
elif [ "$DHD_RC" -eq 1 ]; then
  printf '%s\n' "$DHD" | grep -E "❌|📝|死來源" | sed 's/^/  /' | head -15
  note_bad "有死來源／讀唔到／欄位警報／過期排程（data_health_daily.py）"
else
  printf '%s\n' "$DHD" | tail -8 | sed 's/^/  /'
  note_bad "每日數據健康總檢本身崩潰（exit ${DHD_RC}）"
fi

# ── 研究證據完整性（第二輪第 2 項，2026-11-25）────────────────────────────────
# 證據記錄指住嘅預測快照仲搵唔搵到。NBA 歸檔搬走快照令 research-review 壞咗一個月先有人知；而家第二日就紅。
hdr "研究證據完整性"
EVI=$("$PY" .agents/scripts/evidence_integrity.py --sample 100 2>&1); EVI_RC=$?
if [ "$EVI_RC" -eq 0 ]; then
  printf '%s\n' "$EVI" | sed 's/^/  /'
  # 標記同 evidence_integrity.FIRST_INVENTORY_MARKER 一致（test_evidence_integrity 守住）
  if printf '%s\n' "$EVI" | grep -qx 'EVIDENCE_FIRST_INVENTORY=1'; then
    ok "證據記錄已建立基準（首次，只核對咗舊版記錄數，未能逐 ID 比較歷史）；冇壞，artifact 全部搵到（或者係已知）"
  else
    ok "證據記錄冇少、冇壞，artifact 全部搵到（或者係已知）"
  fi
elif [ "$EVI_RC" -eq 10 ]; then
  printf '%s\n' "$EVI" | sed 's/^/  /'
  warn "外置碟離線，offload 證據未核對（唔係通過）—— 插返碟再跑"
else
  printf '%s\n' "$EVI" | sed 's/^/  /' | head -40
  note_bad "研究證據有問題（睇上面：artifact 搵唔到／改咗、記錄壞咗或者少咗）—— 有 step 搬咗／刪咗證據（搬嘢要抄、原位留低）"
fi

# ── 自動覆盤（自學循環 L1，2026-11-26）──────────────────────────────────────
# 每個完賽日應該有 `<WongChoiControl>/reviews/<au|hkjc>/<日>.json`；核數有缺 = 有場有賽果但用唔到（快照唔齊／斷碟）。
hdr "自動覆盤"
if REV=$("$PY" .agents/skills/shared_racing/scripts/post_review.py --health 2>&1); then
  printf '%s\n' "$REV" | sed 's/^/  /'
  ok "自動覆盤有出、核數 OK"
else
  printf '%s\n' "$REV" | sed 's/^/  /' | tail -6
  warn "自動覆盤冇出或者核數有缺（睇上面）"
fi

# ── 異地加密備份（系統升級第 2 項）──────────────────────────────────────────
hdr "異地加密備份"
if OFF=$("$PY" .agents/scripts/offsite_backup.py status 2>/dev/null); then
  "$PY" - "$OFF" <<'PYOFF'
import json, sys
try:
    s = json.loads(sys.argv[1])
    if not isinstance(s, dict):
        raise ValueError("expected dict")
except (IndexError, ValueError):
    print("  ❌ 異地備份狀態無法解析"); raise SystemExit(20)
if not s.get("configured"):
    print("  ⚠️  未設定（offsite_backup.py init）—— 而家 code 喺 GitHub，但資料冇屋企以外嘅副本"); raise SystemExit(0)
bad = False
warn = False
if s.get("state_valid") is False:
    print("  ❌ 狀態檔無法核實（state_valid=false）"); bad = True
attempt_state = s.get("last_attempt_state")
if attempt_state in ("failed", "invalid"):
    print(f"  ❌ 最近一次執行狀態：{attempt_state}"); bad = True
elif attempt_state == "running":
    print("  ⚠️  最近一次執行未完成（running）"); warn = True
fresh = bool(s.get("fresh"))
mark = "✅" if fresh else "❌"
if not fresh:
    bad = True
print(f"  {mark} {s.get('backend')}：上次成功 {s.get('last_success')}（{s.get('age_hours')} 鐘前），保留 {s.get('generations')} 代")
d = s.get("last_drill_ok")
overdue = s.get("drill_overdue")
print(f"  {'✅' if d and not overdue else '⚠️ '} 還原演練：{'通過' if d else '未做過／失敗'}（{s.get('last_drill_at')}）")
if s.get("last_drill_backup_incomplete"):
    # I477：當日備份未完全成功都照做咗演練；只係標明，唔改紅黃燈（備份本身嘅失敗由上面 fresh／狀態報）
    print("      ↳ 嗰次演練做嘅時候當日備份未完全成功，驗嘅係遠端最新一代，未必包當日漏咗嘅資料")
if d is False:
    warn = True
if overdue:
    # 星期日 04:00 班＋寬限都過咗仍冇演練紀錄（offsite_backup.status 計）；從未演練過係 None，照上面一行報
    print(f"  ⚠️  還原演練逾期：{s.get('drill_due_at')} 嗰班（星期日 04:00 悉尼）之後未有演練紀錄"); warn = True
if bad:
    raise SystemExit(20)
if warn:
    raise SystemExit(10)
PYOFF
  OFF_RC=$?
  case "$OFF_RC" in
    0) ;;
    10) warn "異地備份有警告：未有完成紀錄、還原演練失敗或者逾期（睇上面）" ;;
    20) note_bad "異地加密備份狀態異常（睇上面）" ;;
    *) note_bad "異地加密備份狀態檢查失敗／崩潰（rc=${OFF_RC}）" ;;
  esac
else
  note_bad "異地加密備份 status 命令執行失敗"
fi

# ── 預先登記嘅重測條件 ────────────────────────────────────────────────────
# 2026-08-26：有幾個候選係「證據方向一致但功效唔夠」—— 唔係死咗，係語料未夠厚，
# 每個都喺 docs/experiments/ 寫死咗重測門檻。冇人會記得返嚟睇，所以喺呢度自動報。
# ⚠️ 佢淨係報「夠數喇」，唔會自己跑 A/B —— 自動改模型 = 冇人睇過 golden diff。
printf '\n\033[1m── 預先登記重測 ──\033[0m\n'
RETEST="$("$PY" .agents/skills/au_racing/au_wong_choi_auto/scripts/au_retest_watch.py 2>&1)"
RETEST_RC=$?
if [ "$RETEST_RC" = "10" ]; then
  printf '%s\n' "$RETEST" | sed 's/^/  /'
  warn "有候選夠數重測（見上）"
elif [ "$RETEST_RC" = "0" ]; then
  printf '%s\n' "$RETEST" | grep -E "乾淨|覆蓋|未夠" | sed 's/^/  /'
  ok "冇候選到期"
else
  warn "重測監察跑唔到（rc=${RETEST_RC}）"
fi

# 只比較本機已知遠端 refs；唔 fetch，避免每日健康依賴網絡。
hdr "分支實驗記錄"
EXP_AUDIT=$("$PY" .agents/scripts/experiment_branch_audit.py 2>&1); EXP_RC=$?
case "$EXP_RC" in
  0) ok "$EXP_AUDIT" ;;
  10) printf '%s\n' "$EXP_AUDIT" | sed 's/^/  /'; warn "有實驗記錄未見於 origin/main，請覆核（遠端 refs 可能過期）" ;;
  *) warn "實驗記錄分支檢查失敗（rc=${EXP_RC}）：${EXP_AUDIT}" ;;
esac

# ── 未保存工作 ────────────────────────────────────────────────────────────
# 2026-10-14：主 checkout 停喺 09-05 嘅 release 分支、落後 117 commit，224 個檔
# 嘅工作從來冇 commit；同時仲有 30 個 worktree 有放低咗嘅改動。Claude Code 同
# Codex 都唔會返轉頭睇舊 worktree，所以喺度逐個掃。規則見 AGENTS.md「收工規則」。
hdr "未保存工作"
UNSAVED="$("$PY" .agents/scripts/unsaved_work_audit.py 2>&1)"
UNSAVED_RC=$?
n_warn=0
while IFS=$'\t' read -r kind arg detail; do
  case "$kind" in
    BAD) note_bad "$detail" ;;
    WARN)
      n_warn=$((n_warn+1))
      # Codex worktrees all end in .../<name>/Antigravity-repo; show <name>.
      case "$arg" in
        "$HOME/Antigravity-repo") label="主 checkout" ;;
        */Antigravity-repo) label="$(basename "$(dirname "$arg")")" ;;
        *) label="$(basename "$arg")" ;;
      esac
      [ "$n_warn" -le 5 ] && warn "${label}：${detail}"
      ;;
  esac
done <<< "$UNSAVED"
[ "$n_warn" -gt 5 ] && warn "仲有 $((n_warn-5)) 個（行 python3 .agents/scripts/unsaved_work_audit.py 睇晒）"
case "$UNSAVED_RC" in
  0) ok "主 checkout 喺 main 而且乾淨，冇放低咗嘅 worktree" ;;
  10|20) ;;
  *) warn "未保存工作掃唔到（rc=${UNSAVED_RC}）" ;;
esac

# git 中途俾人殺會留低 index.lock，之後生產版每次更新都失敗。只報告，唔自動刪。
SCHED_ROOT="${WC_SCHEDULER_ROOT:-/Users/imac/wongchoi-scheduler}"
if [ -e "$SCHED_ROOT/.git" ]; then
  if STUCK_LOCK="$("$PY" .agents/scripts/wongchoi_self_update.py --index-lock "$SCHED_ROOT")"; then
    [ -z "$STUCK_LOCK" ] || note_bad "$STUCK_LOCK"
  else
    warn "生產版 git 鎖檔查唔到"
  fi
fi

# ── 通知待核對（K221 notify_once）──────────────────────────────────────────
# 結果不明嘅通知唔會自動重發（怕重複），所以要喺度列出嚟畀人核實。
# 核實後：racing_telegram.py --resolve-notice <key> --as sent|unsent
hdr "通知待核對"
NOTICE_PENDING="$("$PY" .agents/skills/shared_racing/scripts/racing_telegram.py --pending-notices 2>&1)"
NOTICE_RC=$?
case "$NOTICE_RC" in
  0) ok "冇結果不明嘅通知" ;;
  10)
    printf '%s\n' "$NOTICE_PENDING" | cut -f2,3,4 | head -10 | sed 's/^/  /'
    warn "有 $(printf '%s\n' "$NOTICE_PENDING" | grep -c '^PENDING') 條通知結果不明（唔會自動重發）；核實後用 racing_telegram.py --resolve-notice <key> --as sent|unsent"
    ;;
  *) warn "通知待核對查唔到（rc=${NOTICE_RC}）" ;;
esac

# ── 總結 ─────────────────────────────────────────────────────────────────
printf '\n\033[1m════════ 總結 ════════\033[0m\n'
if [ "$PROBLEMS" -gt 0 ]; then
  printf '  \033[31m%s 項要處理\033[0m\n\n' "$PROBLEMS"
else
  printf '  \033[32m冇嚴重問題\033[0m（⚠️ 嗰啲值得睇，但唔急）\n\n'
fi

if [ "$TG" = "1" ]; then
  "$PY" .agents/skills/shared_racing/scripts/racing_telegram.py \
    --message-file "$OUT" >/dev/null 2>&1 && echo "已推去 Telegram"
fi
[ "$PROBLEMS" -gt 0 ] && exit 1 || exit 0
