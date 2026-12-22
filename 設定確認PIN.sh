#!/bin/zsh
# Kelvin 自己行：設定 dashboard「等你決定」嘅 6 位確認 PIN。
# PIN 只會去兩個地方：本機 ~/.wongchoi_decision_pin（只限你讀到）同 Cloudflare 加密 secret。
set -eu
ROOT="${0:A:h}"
read -rs "PIN?輸入 6 位數字 PIN（唔會顯示）: "; print
read -rs "AGAIN?再輸入一次: "; print
[[ "$PIN" == "$AGAIN" ]] || { print -r -- "❌ 兩次唔一樣，未有改動。" >&2; exit 1; }
[[ "$PIN" =~ '^[0-9]{6}$' ]] || { print -r -- "❌ 要啱啱好 6 位數字，未有改動。" >&2; exit 1; }

[ -f "$HOME/.wongchoi_cloudflare.env" ] && { set -a; . "$HOME/.wongchoi_cloudflare.env"; set +a; }
NODE_DIR="$(ls -d "$HOME"/.nvm/versions/node/v2[0-9]*/bin(N) | sort -V | tail -1)"
[ -n "$NODE_DIR" ] && export PATH="$NODE_DIR:$PATH"
cd "$ROOT/Horse_Racing_Dashboard"
VERSION="$(node -p "require('./package.json').devDependencies.wrangler.replace(/^[^0-9]*/, '')")"
print -rn -- "$PIN" | npx --yes "wrangler@$VERSION" pages secret put WC_DECISION_PIN --project-name wongchoi-dashboard \
  || { print -r -- "❌ Cloudflare 未收到，未有改動。" >&2; exit 1; }
( umask 077; print -rn -- "$PIN" > "$HOME/.wongchoi_decision_pin" )
chmod 600 "$HOME/.wongchoi_decision_pin"
print -r -- "✅ 設定好。下次 dashboard 更新之後就生效。"
