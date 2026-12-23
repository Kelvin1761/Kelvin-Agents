#!/usr/bin/env python3
"""把一個 run 嘅結果推去手機。

點解需要：成套嘢喺背景跑，Kelvin 唔喺電腦前就完全睇唔到發生緊乜。2026-08-07
發佈撞到 Cloudflare 25 MiB 上限失敗咗兩晚，dashboard 一直停留喺舊版本 ——
log 入面寫得清清楚楚，但冇人會去睇 log，所以兩日之後先由「點解冇今日賽事」
發現。一個推得到手機嘅訊息就係嗰兩日嘅分別。

支援兩個出口，兩個都係純 HTTPS POST，所以喺 launchd 底下一樣行得：

  WC_NOTIFY_TELEGRAM_TOKEN + WC_NOTIFY_TELEGRAM_CHAT
                         Telegram bot。最簡單嗰個：@BotFather 開個 bot 免費、即時、
                         唔使商業帳號、唔使中間商。
  WC_NOTIFY_NTFY_TOPIC   ntfy.sh 嘅 topic 名。連 bot 都唔使開，但 topic 名就係
                         唯一嘅保護 —— 改個估唔到嘅。
  WC_NOTIFY_WEBHOOK      任何收 JSON 嘅 URL。WhatsApp 要行呢條 —— Twilio /
                         Zapier / Make 嗰邊接住再轉去 WhatsApp（WhatsApp 官方
                         API 一定要有商業帳號，冇得直接 POST）。

⚠️ token 由 env 讀，**唔會寫入版本控制、亦唔應該貼入對話**。runner 會 source
`~/.wongchoi_notify.env`（gitignore 唔到嘅位置，喺 repo 外面），你自己開嗰個檔。

  WC_NOTIFY_ONLY_PROBLEMS=1  只喺 partial / failed 至出聲。

⚠️ 通知失敗**唔可以**令 run 失敗 —— run 已經做完晒嘢，通知只係報告。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

TIMEOUT = 20
ICON = {"ok": "✅", "partial": "⚠️", "failed": "❌", "running": "⏳"}


def speed_stage4_summary(run: dict) -> str | None:
    """一次性、非敏感嘅 WinningTime Stage 4 手機摘要。"""
    steps = run.get("steps") or []
    gate = next(
        (step for step in reversed(steps)
         if step.get("step") == "speed-stage4-gate"
         and step.get("status") == "created"),
        None,
    )
    if not gate:
        return None
    if gate.get("candidate_status") == "passed":
        return (
            "🏁 WinningTime 速度盲測完成：Stage 4 通過；現行模型未改。"
            "下一步請喺 Codex 回覆「準備 speed candidate release」；"
            "收到真正 commit SHA 前唔好批准。"
        )
    return (
        "🏁 WinningTime 速度盲測完成：Stage 4 未通過；"
        "現行模型保持不變，唔使批准或做任何操作。"
    )


def summarise(run: dict) -> tuple[str, str]:
    """run JSON → (標題, 內文)。內文要喺手機通知一眼睇晒。"""
    status = run.get("status") or "?"
    mode_key = run.get("mode")
    mode = "晚更" if mode_key == "evening" else "晚更分析" if mode_key == "evening-analyse" else "早更"
    icon = ICON.get(status, "•")
    day = run.get("review_day") or ""
    mins = round((run.get("duration_seconds") or 0) / 60)

    added = run.get("races_added") or []
    updated = run.get("races_updated") or []
    archived = run.get("races_archived") or []
    lines = []
    if added:
        lines.append(f"新分析 {len(added)} 個場次／"
                     f"{sum(len(r.get('races') or []) for r in added)} 場")
    if updated:
        lines.append(f"重評分 {len(updated)} 個場次")
    if archived:
        lines.append(f"歸檔 {len(archived)} 個場次")

    dep = run.get("cloudflare_deployment") or {}
    if dep.get("skipped"):
        lines.append("發佈：冇變動，唔使發")
    elif dep.get("ok"):
        v = (dep.get("verified") or {}).get("ok")
        lines.append("發佈：成功" + ("、已核實上線" if v else "、但核實唔到"))
    elif dep:
        lines.append(f"發佈：失敗 —— {str(dep.get('detail'))[:80]}")
    elif mode_key == "evening-analyse":
        lines.append("發佈：留待 22:30 晚更發佈")
    else:
        lines.append("發佈：冇行到")

    # 只顯示三條，所以發佈結果（連場次名單）要排先，唔好俾逐場錯誤迫走。
    errs = sorted(run.get("errors") or [], key=lambda e: e.get("step") != "progressive-publication")
    for e in errs[:3]:
        # 發佈超時嗰句有齊已確認／未確認場次名單，唔可以切走一半。
        limit = 500 if e.get("step") == "progressive-publication" else 100
        lines.append(f"❌ {e.get('step')}: {str(e.get('message'))[:limit]}")
    pending = sorted({m.get("status") for m in run.get("meetings_processed") or []}
                     & {"pending_extraction", "pending_results", "partial_results",
                        "refresh_deferred", "awaiting_source",
                        "source_never_listed"})
    if pending:
        lines.append("未完成：" + "、".join(pending) + "（下次排程接住做）")

    ver = run.get("code_version") or {}
    if ver.get("update_warning"):
        lines.append(f"⚠️ 版本更新：{str(ver['update_warning'])[:180]}")
    if ver.get("engine_dirty"):
        lines.append(f"⚠️ 引擎有 {len(ver['engine_dirty'])} 個未 commit 嘅檔")

    speed_result = speed_stage4_summary(run)
    if speed_result:
        lines.append(speed_result)

    title = f"{icon} AU {mode} {status} · {day} · {mins} 分鐘"
    return title, "\n".join(lines) or "冇動作"


def post(url: str, data: bytes, headers: dict) -> str | None:
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return None if 200 <= r.status < 300 else f"HTTP {r.status}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return f"{type(exc).__name__}: {exc}"


def telegram_targets(audience: str = "primary") -> list[str]:
    """收件人。⚠️ 分兩層，而且預設係最窄嗰層。

    `primary`  只有 Kelvin —— 運維訊息（診斷、體檢、自動補救）行呢層。入面有
               檔案路徑、commit、log 節錄，對第三者係雜訊，亦唔應該外傳。
    `content`  Kelvin 加 `WC_NOTIFY_TELEGRAM_EXTRA` 嗰啲 —— 賽事分析同表現。
               佢哋**淨係收**，指令權限唔會跟住畀（bot 仍然只回應 primary）。
    """
    primary = os.environ.get("WC_NOTIFY_TELEGRAM_CHAT")
    out = [primary] if primary else []
    if audience == "content":
        extra = os.environ.get("WC_NOTIFY_TELEGRAM_EXTRA") or ""
        out += [c.strip() for c in extra.replace(";", ",").split(",")
                if c.strip() and c.strip() != primary]
    return out


LIMIT = 3800  # Telegram 單條上限 4096，留位畀分條標記


def split_blocks(text: str, limit: int = LIMIT) -> list[str]:
    """太長就喺**馬場邊界**斷開，唔會斷喺一個馬場中間。

    ⚠️ 星期六九個馬場七十幾場大約 5,500 字，超過 Telegram 4096 上限 —— 唔分條
    嘅話會被截，而被截嗰啲一定係排在後面嘅馬場，即係靜靜咁少報。
    """
    if len(text) <= limit:
        return [text]
    blocks = text.split("\n\n")
    parts, cur = [], ""
    for b in blocks:
        candidate = (cur + "\n\n" + b) if cur else b
        if len(candidate) > limit and cur:
            parts.append(cur)
            cur = b
        else:
            cur = candidate
    if cur:
        parts.append(cur)
    # 單一段（例如一長串冇空行嘅清單）仍然超長：先按行、再按字硬切，唔准一段 >limit（Sol r2）
    hard = []
    for part in parts:
        while len(part) > limit:
            cut = part.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            hard.append(part[:cut])
            part = part[cut:].lstrip("\n")
        if part:
            hard.append(part)
    parts = hard
    n = len(parts)
    return [f"{p}\n\n（{i}/{n}）" for i, p in enumerate(parts, 1)]


def _record_notice(text, status):
    try:
        skills = str(Path(__file__).resolve().parents[2])
        if skills not in sys.path:
            sys.path.insert(0, skills)
        from shared_wong_choi.notice_intake import record
        record(text, sender=Path(sys.argv[0]).stem, status=status)
    except Exception:
        pass


def push(text: str, title: str = "🏇 AU 覆盤",
         audience: str = "primary", include_ntfy: bool = True) -> list[str]:
    """推一段自訂文字（覆盤／摘要用）。太長會喺馬場邊界分條。"""
    disabled = os.environ.get("WC_TELEGRAM_DISABLE", "").strip().lower() in {"1", "true", "yes"}
    tok = os.environ.get("WC_NOTIFY_TELEGRAM_TOKEN")
    chunks = split_blocks(text)
    out = ["telegram: skipped (disabled)"] if disabled else []
    for chat in (telegram_targets(audience) if tok and not disabled else []):
        for chunk in chunks:
            err = post(f"https://api.telegram.org/bot{tok}/sendMessage",
                       json.dumps({"chat_id": chat, "text": chunk,
                                   "disable_web_page_preview": True},
                                  ensure_ascii=False).encode("utf-8"),
                       {"Content-Type": "application/json"})
            out.append(f"telegram(…{str(chat)[-4:]}): "
                       f"{'ok' if err is None else err}")
    if audience == "primary" and any(x.startswith("telegram(…") for x in out):
        _record_notice(text, "request_failed" if any(not x.endswith(": ok") for x in out) else "sent")
    topic = os.environ.get("WC_NOTIFY_NTFY_TOPIC") if include_ntfy else None
    if topic:
        # ⚠️ 用 `text` 唔用 `chunk` —— 之前 loop 覆寫咗個變數名，ntfy 只會收到
        # 最後一條，即係長訊息喺 ntfy 嗰邊靜靜咁少咗前面幾段。
        for chunk in chunks:
            err = post(f"https://ntfy.sh/{topic}", chunk.encode("utf-8"), {})
            out.append(f"ntfy: {'ok' if err is None else err}")
    return out


def send(run: dict) -> list[str]:
    """回一串「邊個出口點樣」嘅描述。冇配置就回空。"""
    disabled = os.environ.get("WC_TELEGRAM_DISABLE", "").strip().lower() in {"1", "true", "yes"}
    status = run.get("status") or "?"
    if (os.environ.get("WC_NOTIFY_ONLY_PROBLEMS") and status == "ok"
            and not speed_stage4_summary(run)):
        return ["skipped: 只報問題"]

    title, body = summarise(run)
    out = []
    tg_token = os.environ.get("WC_NOTIFY_TELEGRAM_TOKEN")
    tg_chat = os.environ.get("WC_NOTIFY_TELEGRAM_CHAT")
    if disabled:
        out.append("telegram: skipped (disabled)")
    elif tg_token and tg_chat:
        # 純文字，唔用 Markdown —— 場次名同錯誤訊息入面嘅 `_`、`*`、`[` 會令
        # Telegram 嘅 Markdown parser 直接拒收成條訊息，變成靜靜咁冇通知。
        payload = json.dumps({"chat_id": tg_chat,
                              "text": f"{title}\n\n{body}",
                              "disable_web_page_preview": True}).encode("utf-8")
        err = post(f"https://api.telegram.org/bot{tg_token}/sendMessage",
                   payload, {"Content-Type": "application/json"})
        out.append(f"telegram: {'ok' if err is None else err}")
        _record_notice(f"{title}\n\n{body}", "sent" if err is None else "request_failed")
    elif tg_token or tg_chat:
        out.append("telegram: 只設咗一半（token 同 chat id 兩樣都要）")
    topic = os.environ.get("WC_NOTIFY_NTFY_TOPIC")
    if topic:
        err = post(f"https://ntfy.sh/{topic}", body.encode("utf-8"),
                   {"Title": title.encode("utf-8").decode("latin-1", "replace"),
                    "Priority": "high" if status == "failed" else "default",
                    "Tags": "horse"})
        out.append(f"ntfy: {'ok' if err is None else err}")
    hook = os.environ.get("WC_NOTIFY_WEBHOOK")
    if hook:
        payload = json.dumps({"title": title, "body": body, "status": status,
                              "mode": run.get("mode"),
                              "review_day": run.get("review_day")},
                             ensure_ascii=False).encode("utf-8")
        err = post(hook, payload, {"Content-Type": "application/json"})
        out.append(f"webhook: {'ok' if err is None else err}")
    return out


def main() -> int:
    if len(sys.argv) < 2:
        print("用法：au_notify.py <run-json>  |  --test")
        return 2
    if sys.argv[1] == "--test":
        run = {"status": "partial", "mode": "evening", "review_day": "2026-08-09",
               "duration_seconds": 4200,
               "races_added": [{"races": [1, 2, 3]}, {"races": [1, 2]}],
               "races_archived": [{"meeting": "x"}],
               "cloudflare_deployment": {"ok": True, "verified": {"ok": True}},
               "errors": [], "meetings_processed": [{"status": "pending_extraction"}],
               "code_version": {"engine_dirty": None}}
    else:
        run = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    title, body = summarise(run)
    print(title); print(body); print()
    print("送出：", send(run) or "冇配置任何出口 —— 睇 au_notify_setup.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
