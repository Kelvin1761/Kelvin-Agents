#!/usr/bin/env bash
# 備份去外置碟。你而家完全冇本機備份 —— 呢個係外置碟最有價值嘅用途。
#
#   ./備份.sh          備份 repo + 賽果資料
#   ./備份.sh --verify 只核對上次備份，唔複製
#
# 備份咩：
#   code（repo，連 git 歷史）  → 改壞咗可以還原
#   賽果／分析資料             → 呢啲重新抽唔返（Sportsbet 冇歷史 API）
#
# 唔備份咩，同點解：
#   .venv / node_modules      → 重新裝就有
#   .sportsbet_cache          → 30 日滾動 cache，過期無用
#   .claude/worktrees         → 只係分支副本，git 已經有
#   tennis_wc.db              → 1.76GB 每日重寫；ML 資料唔係唯一副本
set -uo pipefail
cd "$(dirname "$0")"

DISK="/Volumes/Kelvin Hardisk 1"
DEST="$DISK/Antigravity-Backup"

EXCLUDES=(
  --exclude '.venv/' --exclude '.venv-*/' --exclude 'node_modules/'
  --exclude '__pycache__/' --exclude '.pytest_cache/'
  --exclude '.sportsbet_cache/' --exclude '.ra_cache/'
  --exclude '.claude/worktrees/'
  --exclude '*.db-wal' --exclude '*.db-shm'
)

SOURCES=(
  "/Users/imac/Antigravity-repo"
  "/Users/imac/WongChoiData"
)

# 拔咗碟之後可以剩返一個同名資料夾，淨係睇資料夾存在就會「備份」返落內置碟。
# 同歸檔、健康檢查共用一個判斷：真係掛載點，而且同來源唔同裝置。
check_disk() {
  python3 - "$DISK" "$@" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, ".agents/skills")
from shared_wong_choi.artifact_archive import volume_error
error = volume_error(Path(sys.argv[1]), *[p for p in map(Path, sys.argv[2:]) if p.exists()])
if error:
    print(f"❌ 外置碟用唔到（{error}）—— 插返好隻碟先", file=sys.stderr)
    raise SystemExit(1)
PY
}
check_disk "${SOURCES[@]}" || exit 1

if [ "${1:-}" = "--verify" ]; then
  echo "── 核對上次備份 ──"
  VERIFY_STATUS=0
  for src in "${SOURCES[@]}"; do
    name=$(basename "$src")
    if [ ! -d "$src" ] || [ ! -d "$DEST/$name" ]; then echo "  ❌ $name 來源或備份目錄不存在"; VERIFY_STATUS=1; continue; fi
    out=$(rsync -an --itemize-changes "${EXCLUDES[@]}" "$src/" "$DEST/$name/" 2>&1); rc=$?
    if [ "$rc" -ne 0 ] && [ "$rc" -ne 24 ]; then echo "  ❌ $name 核對失敗（rsync exit ${rc}）：$out"; VERIFY_STATUS=1; continue; fi
    diff_count=$(printf '%s\n' "$out" | grep -c '^[<>ch.]' || true)
    if [ "${diff_count:-0}" -eq 0 ]; then
      echo "  ✅ $name 同本機一致（$(du -sh "$DEST/$name" 2>/dev/null | cut -f1)）"
    else
      echo "  ⚠️  $name 有 $diff_count 個檔同本機唔同 —— 跑一次 ./備份.sh 更新"
    fi
  done
  exit "$VERIFY_STATUS"
fi

mkdir -p "$DEST"
STATUS=0
for src in "${SOURCES[@]}"; do
  name=$(basename "$src")
  echo ""
  echo "── $name ──"
  if [ ! -d "$src" ]; then echo "  ❌ 來源唔存在"; STATUS=1; continue; fi
  check_disk "$src" || { echo "❌ 備份中途外置碟唔見咗，停手" >&2; exit 1; }
  # --delete keeps the backup an accurate mirror rather than an ever-growing
  # pile; without it a file you deliberately removed lives on forever and the
  # backup slowly stops resembling what you actually have.
  out=$(rsync -a --delete "${EXCLUDES[@]}" "$src/" "$DEST/$name/" 2>&1); rc=$?
  # rsync 24 = 只係有檔喺點算之後、複製之前消失（例如排程寫緊嘅暫存檔），其他照抄齊。
  # 只放過呢一種；23（部分失敗）同其他錯誤照樣算失敗。
  vanished=$(printf '%s\n' "$out" | grep -F 'file has vanished: ' || true)
  printf '%s\n' "$out" | grep -vF 'file has vanished: ' | tail -3
  if [ "$rc" -eq 0 ]; then
    echo "  ✅ $(du -sh "$DEST/$name" 2>/dev/null | cut -f1)"
  elif [ "$rc" -eq 24 ]; then
    echo "  ✅ $(du -sh "$DEST/$name" 2>/dev/null | cut -f1)（⚠️ $(printf '%s\n' "$vanished" | grep -c .) 個檔中途消失，已跳過）："
    printf '%s\n' "$vanished" | sed 's/.*file has vanished: /      /'
  else
    echo "  ❌ 失敗（rsync exit ${rc}）"; STATUS=1
  fi
done

check_disk "${SOURCES[@]}" || { echo "❌ 備份中途外置碟唔見咗，唔寫完成時間" >&2; exit 1; }
if [ "$STATUS" -eq 0 ]; then
  # 寫唔到（碟滿、唯讀、權限）就要報錯：唔係健康檢查會一直睇住舊時間，以為備份冇跑過或者照當舊嗰次（I473）
  if date '+%Y-%m-%d %H:%M:%S %Z' > "$DEST/.last_backup"; then
    echo "備份時間記錄喺 $DEST/.last_backup"
  else
    echo "❌ 檔案已同步，但寫唔到備份時間 $DEST/.last_backup" >&2; STATUS=1
  fi
else
  echo "❌ 檔案同步未全部成功，唔更新完成時間"
fi

# launchd can verify the D1 export locally but macOS TCC may deny removable
# volume access. A foreground backup has that access, so complete the latest
# immutable snapshot's canonical WARM copy and catalog record here. This does
# not query or mutate the remote D1 database.
echo ""
echo "── 中央旺財 D1 WARM ──"
if python3 .agents/skills/central_wong_choi/scripts/central_wong_choi.py \
  dashboard-backup-warm --warm-root "$DISK/WongChoi-Archive" --json; then
  echo "  ✅ D1 WARM second copy 已驗證"
else
  echo "  ❌ D1 WARM second copy 失敗"; STATUS=1
fi

echo ""
[ "$STATUS" -eq 0 ] && echo "✅ 完成" || echo "❌ 有部分失敗"
exit "$STATUS"
