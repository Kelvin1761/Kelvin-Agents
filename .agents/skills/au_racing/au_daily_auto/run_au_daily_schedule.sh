#!/bin/zsh
# launchd 入口。launchd 唔會 source shell profile，所以 PATH 要喺呢度砌返。
#
# ⚠️ 一定要有 node/npx —— `Horse_Racing_Dashboard/deploy.sh` 靠 `npx wrangler@4.86.0`
#    發佈。launchd 預設 PATH 冇 nvm，冇咗呢段就會「分析成功、發佈靜靜失敗」。
#
# 2026-08-05 搬遷：AU 分析樹由 Google Drive 搬落本機硬碟。launchd spawn 出嚟嘅
# process 係另一個 TCC context，完全冇 CloudStorage 權限 —— 實測 preflight 一開工
# 就 `PermissionError: [Errno 1] Operation not permitted` 死咗。Tennis 2026-07-14
# 行過同一條路。呢度明確 export 兩個 root，唔靠 repo 裏面嗰個 gitignore 嘅
# dotfile（worktree／新 clone 都唔會有）：
#   WONGCHOI_AU_DATA_ROOT    本機 source of truth，引擎讀寫呢邊
#   WONGCHOI_AU_MIRROR_ROOT  Drive 鏡像，best-effort（launchd 底下寫唔入就 warn）
set -u

MODE="${1:-evening}"
shift 2>/dev/null || true

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h:h:h:h}"
CONTROL_PLANE="$PROJECT_ROOT/.agents/skills/shared_wong_choi/control_plane.py"
NETWORK_READINESS="$PROJECT_ROOT/.agents/skills/shared_wong_choi/network_readiness.py"

: "${WONGCHOI_AU_DATA_ROOT:=$HOME/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing}"
# Google Drive 鏡像 2026-11-21 退役（Kelvin：冇人睇 Drive）。只有明確設定先鏡像。
export WONGCHOI_AU_DATA_ROOT
if [ -n "${WONGCHOI_AU_MIRROR_ROOT:-}" ]; then export WONGCHOI_AU_MIRROR_ROOT; fi

# 本機 root 唔見咗就即刻死，唔好靜靜跌返 Drive 然後喺 preflight 出一個誤導訊息。
if [ ! -d "$WONGCHOI_AU_DATA_ROOT" ]; then
  print -r -- "FATAL: 本機 AU 資料根唔見咗：$WONGCHOI_AU_DATA_ROOT" >&2
  print -r -- "       （2026-08-05 由 Drive 搬過嚟。睇 au_daily_auto/README.md）" >&2
  exit 1
fi

# nvm 唔會喺 launchd 底下 load，所以直接揀最新一個裝好嘅 node bin。
NODE_BIN=""
setopt null_glob
for candidate in "$HOME"/.nvm/versions/node/*/bin; do
  NODE_BIN="$candidate"
done
unsetopt null_glob
[ -n "$NODE_BIN" ] && PATH="$NODE_BIN:$PATH"
PATH="/usr/local/bin:/opt/homebrew/bin:$PATH:/usr/bin:/bin:/usr/sbin:/sbin"
export PATH

# 通知設定。⚠️ 住喺 repo 外面，所以永遠唔會意外 commit 咗個 token 出去。
# 內容例：
#   export WC_NOTIFY_TELEGRAM_TOKEN=123456:AA...
#   export WC_NOTIFY_TELEGRAM_CHAT=123456789
#   export WC_NOTIFY_ONLY_PROBLEMS=1        # 想淨係出事先出聲就解除註解
NOTIFY_ENV="$HOME/.wongchoi_notify.env"
[ -f "$NOTIFY_ENV" ] && source "$NOTIFY_ENV"

cd "$PROJECT_ROOT" || exit 1

# launchd 會喺 Mac 剛睡醒、Wi-Fi/DNS 仲未 ready 嗰刻準時開 job。2026-09-11
# 22:00 實測：GitHub、Cloudflare dashboard 同 Sportsbet 三個獨立 host 一齊
# `Could not resolve host`，五分鐘後全部正常。直接開 pipeline 會變成一條假嘅
# review failure 加一條假嘅 discovery failure，仲會先推 partial 警報。先用 DNS
# readiness gate 等最多 5 分 45 秒；超時仍然照開工，保留原本 fail-closed 行為同
# control-plane retry。每段 sleep 最長 60 秒，唔會一鋪不可觀測咁瞓幾分鐘。
#
# 晚間兩班等耐啲（2026-12-25 斷網成晚：22:30 班連重試三次，每次冇網照行約 75 分鐘，
# 全程揸住鎖）。喺呢度等未攞鎖，亦唔食 pipeline 嘅時間上限。到鐘仍冇網就照舊開工。
# 等候可能跨過午夜，所以開工嗰刻就釘死日期；人手畀嘅 --date／--today 排後面，照樣優先。
# 部 Mac 瞓過午夜先補開嘅，照計前一晚嗰班：用當日日期會分析錯賽日，兼霸咗當晚正式嗰班嘅身份。
# 中午前開 = 補跑尋晚（同 in_evening_recovery_window 一樣）；自己畀 --slot 嘅唔係排程，照用當日。
NETWORK_UNTIL=()
RUN_DAY=()
case "$MODE" in
  evening-analyse) NETWORK_UNTIL=(--until 21:30) ;;
  # 02:00 = 當晚可補跑上限（in_evening_recovery_window），亦避開 02:30 體檢。
  evening) NETWORK_UNTIL=(--until 02:00) ;;
esac
if (( ${#NETWORK_UNTIL} )); then
  NOW_SYDNEY="$(TZ=Australia/Sydney date '+%F %H')"
  DAY="${NOW_SYDNEY% *}"
  if (( 10#${NOW_SYDNEY#* } < 12 )) && [[ -z "${(M)@:#--(scheduled-|)slot(|=*)}" ]]; then
    DAY="$(/usr/bin/python3 -c 'import datetime as d, sys; print(d.date.fromisoformat(sys.argv[1]) - d.timedelta(1))' "$DAY")"
  fi
  RUN_DAY=(--date "$DAY")
  # 未有正式 run log 之前留低記錄，重開機或者重裝排程殺咗呢班，補跑檢查先會知。
  REVIEW_DAY="$DAY"
  for (( i = 1; i < $#; i++ )); do
    [[ "${argv[i]}" == --(today|date) ]] && REVIEW_DAY="${argv[i+1]}"
  done
  export WC_WAITING_RECORD="$SCRIPT_DIR/logs/waiting-$MODE-${NOW_SYDNEY//[- ]/}-$$.json"
  NETWORK_UNTIL+=(--waiting-record "$WC_WAITING_RECORD" --waiting-pid $$ --mode "$MODE" --review-day "$REVIEW_DAY")
fi
if ! /usr/bin/python3 "$NETWORK_READINESS" "${NETWORK_UNTIL[@]}" \
    --host github.com \
    --host wongchoi-dashboard.pages.dev \
    --host www.sportsbet.com.au; then
  print -r -- "⚠️ 網絡 readiness 等候完仍未齊；照開工，遠端步驟會按原有安全規則重試／fail closed" >&2
fi

# ── 追上最新模型 ────────────────────────────────────────────────────────────
# ⚠️ 呢個 checkout 專屬排程，冇人喺度改嘢，所以 fast-forward 係安全嘅。
# 點解要有：2026-08-09 實測，共用嗰個 repo 喺我 commit 完幾分鐘之後已經俾另一個
# session 換咗去 tennis 分支。嗰次啱啱好仍然含住所有 AU 修正 —— 但一條舊分支就
# 會靜靜咁用舊模型評分，而冇任何嘢會投訴。
#
# 舊版可能將新增場次寫入 repo；先遷移到 runtime cache，保留 dirty 檔待人處理。
if [ -z "${WC_AU_NO_SELF_UPDATE:-}" ]; then
  SELF_UPDATE="$PROJECT_ROOT/.agents/scripts/wongchoi_self_update.py"
  MAPPING=".agents/skills/au_racing/data/sb_archive_meeting_ids.json"
  WC_AU_CODE_UPDATE_WARNING=""
  export WC_AU_CODE_UPDATE_WARNING
  if ! git diff --quiet -- "$MAPPING" 2>/dev/null; then
    MAP_SEED="$(mktemp -t wc_mapping_seed)"
    if ! git show "HEAD:$MAPPING" > "$MAP_SEED" || ! /usr/bin/python3 "$SCRIPT_DIR/merge_mapping.py" --migrate "$MAP_SEED" "$MAPPING"; then
      rm -f "$MAP_SEED"
      print -r -- "FATAL: 舊 meeting-ID mapping 遷移失敗，今次唔開工" >&2
      [ -n "${WC_WAITING_RECORD:-}" ] && rm -f "$WC_WAITING_RECORD"    # 自己收工，唔係被殺
      exit 1
    fi
    rm -f "$MAP_SEED"
    WC_AU_CODE_UPDATE_WARNING="舊 meeting-ID mapping 已遷移至 cache；repo 仍有本機改動，請人手處理"
    print -r -- "⚠️ $WC_AU_CODE_UPDATE_WARNING" >&2
  else
    # 同其他 wrapper 共用一套更新：一次揸鎖做晒。警告會自己印去 stderr，呢度攞埋交畀排程。
    WC_AU_CODE_UPDATE_WARNING="$(/usr/bin/python3 "$SELF_UPDATE" --print-warning "$PROJECT_ROOT")" \
      || WC_AU_CODE_UPDATE_WARNING="自動更新程式行唔到 —— 未能核實 production code 係咪最新，今次用現有版本"
  fi
  print -r -- "▶ 版本 $(git rev-parse --short HEAD) ($(git rev-parse --abbrev-ref HEAD))"
fi

exec /usr/bin/python3 "$CONTROL_PLANE" --domain au --mode "$MODE" "${RUN_DAY[@]}" "$@"
