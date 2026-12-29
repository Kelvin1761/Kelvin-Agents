#!/usr/bin/env python3
"""兩條人真係想睇嘅推送。

`morning`：退出馬、場地狀況變化、排名有冇郁。開跑前你想知嘅就係呢三樣。
`evening`：新一日嘅分析做好咗、上咗線冇。

⚠️ 兩條都只喺**真係有嘢講**嗰陣先發。冇變動嗰朝仍然出一條「一切照舊」係製造
雜訊，而雜訊嘅代價係你開始無視通知 —— 跟住真出事嗰次就會漏咗。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


BLEND_REASONS = {
    "no_time": "舊記錄未分原因",
    "unknown_start": "開跑時間未能核實", "own_start_near": "同場地有賽事即將開跑，先出單",
    "other_start_near": "其他場地有賽事即將開跑，先出單", "budget": "今班混合時間預算不足",
    "receipt": "新預測未能寫成有效收據", "cloud_down": "雲端連續失敗，今次唔再試",
    "no_prediction": "攞唔到新模型預測", "error": "程式出錯，照原有模型", "too_close": "太近開跑",
    "not_ready": "太近開跑或者排位資料未齊", "cloud_unverified": "未能核實雲端機已停，今次唔再開",
}


def blend_outcomes(steps) -> dict:
    """同班每場最後一次收據核對；None = 有效收據。舊 run 只知全批原因。"""
    latest = {}
    for step in steps:
        if step.get("step") != "model-blend":
            continue
        reasons = {race: reason for reason, races in step.get("fallback", {}).items() for race in races}
        for race in step["wanted"]:
            reason = reasons.get(race, step["result"])
            latest[step["meeting"], race] = None if race in step["used"] else reason
    return latest


def _venue(name: str) -> str:
    return name[11:].rsplit(" Race", 1)[0]


def morning(run: dict) -> str | None:
    scratch = run.get("scratchings_detected") or []
    track = run.get("track_changes_detected") or []
    changes = run.get("analysis_changes") or []
    # ⚠️ 「冇郁」同「冇查過」係兩件事。舊 run 冇 `ranking_moved` 呢個 key（排名
    # 捕捉 2026-08-10 先加），報「頭三揀冇郁」等於畀一個假保證。
    tracked = [c for c in changes if "ranking_moved" in c]
    moved = [(c["meeting"], m) for c in tracked for m in (c["ranking_moved"] or [])]
    drift = run.get("market_drift") or []
    if not (scratch or track or moved or drift):
        return None

    lines = [f"🌅 早更覆核 {run.get('review_day', '')}"]

    if scratch:
        by_meet: dict[str, list[str]] = {}
        for s in scratch:
            bits = []
            if s.get("scratched"):
                bits.append("退出 #" + "、#".join(s["scratched"]))
            if s.get("emergencies_in"):
                bits.append("後備入替 #" + "、#".join(s["emergencies_in"]))
            if bits:
                by_meet.setdefault(_venue(s["meeting"]), []).append(
                    f"R{s['race']} {' / '.join(bits)}")
        if by_meet:
            lines.append("\n🐴 出賽名單變動")
            for venue, items in by_meet.items():
                lines.append(f"· {venue}：" + "；".join(items[:6])
                             + ("…" if len(items) > 6 else ""))

    if track:
        seen: dict[str, set] = {}
        for c in track:
            a, b = (c["change"] + ["", ""])[:2]
            a = "／".join(a) if isinstance(a, list) else a
            seen.setdefault(_venue(c["meeting"]), set()).add(f"{a} → {b}")
        lines.append("\n🌦 場地狀況")
        for venue, moves in seen.items():
            lines.append(f"· {venue}：" + "、".join(sorted(moves)))

    if drift:
        # 開跑前最有用嘅一行：歷史上飛起 >25% 嘅揀馬入位率 32%，正常 54%。
        lines.append("\n⚠️ 市場離棄（歷史入位率 32%，正常 54%）")
        for x in sorted(drift, key=lambda y: -y["move"])[:8]:
            mark = "①" if x["rank"] == 1 else "②"
            lines.append(f"· {_venue(x['meeting'])} R{x['race']} {mark}{x['horse']}"
                         f"  ${x['was']:g} → ${x['now']:g}"
                         f"（+{100*x['move']:.0f}%）")
        if len(drift) > 8:
            lines.append(f"  （另有 {len(drift)-8} 匹）")

    lines.append("\n📊 排名")
    if moved:
        for meeting, m in moved[:8]:
            lines.append(f"· {_venue(meeting)} R{m['race']}")
            lines.append(f"    前：{' / '.join(m['before'])}")
            lines.append(f"    後：{' / '.join(m['after'])}")
        if len(moved) > 8:
            lines.append(f"  （另有 {len(moved)-8} 場有變）")
    elif tracked:
        lines.append("· 重評分之後頭三揀冇郁")
    else:
        lines.append("· （呢個 run 未有記錄排名前後對比）")
    return "\n".join(lines)


def _unanalysed(run: dict) -> list[str]:
    """API 話有、但根本冇分析嘅場次（來源未列出）。"""
    out = []
    for m in run.get("meetings_processed") or []:
        status = m.get("status")
        if status in ("awaiting_source", "source_never_listed"):
            tail = "（來源未列出，之後會再試）" if status == "awaiting_source" \
                else "（已開跑，冇賽前分析）"
            out.append(f"· {_venue(m['meeting'])}{tail}")
    return sorted(set(out))


def evening(run: dict) -> str | None:
    added = run.get("races_added") or []
    missing = _unanalysed(run)
    if not added and not missing:
        return None
    if not added:
        return "\n".join(["⚠️ 有澳洲場次未有分析", ""] + missing)
    dep = run.get("cloudflare_deployment") or {}
    progressive = run.get("progressive_publication") or {}
    rejected = run.get("publication_rejected") or {}
    pending = progressive.get("pending") or []
    live = (dep.get("verified") or {}).get("ok")
    total = sum(len(r.get("races") or []) for r in added)
    lines = [f"🆕 新分析已完成 · {len(added)} 個馬場 / {total} 場", ""]
    for r in sorted(added, key=lambda x: x["meeting"]):
        n = len(r.get("races") or [])
        going = r.get("going") or "—"
        flag = "" if r.get("complete", True) else "  ⚠️ 未齊"
        lines.append(f"· {_venue(r['meeting'])} — {n} 場 · {going}{flag}")
    lines.append("")
    if rejected or pending:
        published = progressive.get("published") or {}
        lines.append(f"⚠️ 部分上線：{len(published)} 個馬場已確認；其餘保留待處理")
        for name in sorted(set(rejected) | set(pending)):
            lines.append(f"· {_venue(name)}：未更新上線")
    elif dep.get("skipped"):
        lines.append("發佈：冇變動，唔使發")
    elif live:
        lines.append("✅ 已上線並核實 —— dashboard 睇得到")
    elif dep.get("ok"):
        lines.append("⚠️ 發佈完成但核實唔到，體檢會跟進")
    else:
        lines.append("❌ 未發佈得到 —— 體檢會嘗試補發")
    if missing:
        lines += ["", "⚠️ 以下場次未有分析："] + missing
    return "\n".join(lines)


def evening_content(run: dict) -> str | None:
    """Kelvin + Heison 收嘅版本：淨係「分析好咗」同 dashboard 睇唔睇得到。

    2026-11-05 Kelvin：ROI 同「分析已完成」發俾兩個人，錯誤同系統訊息淨係發
    Kelvin。`evening()` 會夾住「❌ 未發佈得到」「⚠️ 以下場次未有分析」呢類運維
    句子，以前成條發俾 Heison。嗰啲細節 Kelvin 經 run status（`au_notify.send`）
    同 `alert_now` 已經收到，所以呢度只留讀者用得着嘅一句。
    """
    added = run.get("races_added") or []
    if not added:
        return None
    dep = run.get("cloudflare_deployment") or {}
    progressive = run.get("progressive_publication") or {}
    held = set(run.get("publication_rejected") or {}) | set(progressive.get("pending") or [])
    live = (dep.get("verified") or {}).get("ok") or dep.get("skipped")
    total = sum(len(r.get("races") or []) for r in added)
    lines = [f"🆕 新分析已完成 · {len(added)} 個馬場 / {total} 場", ""]
    for r in sorted(added, key=lambda x: x["meeting"]):
        n = len(r.get("races") or [])
        going = r.get("going") or "—"
        later = "（稍後上線）" if r["meeting"] in held else ""
        lines.append(f"· {_venue(r['meeting'])} — {n} 場 · {going}{later}")
    lines.append("")
    lines.append("✅ dashboard 睇得到" if live and not held else "⏳ dashboard 稍後更新")
    return "\n".join(lines)


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "morning"
    path = sys.argv[2] if len(sys.argv) > 2 else None
    if path:
        run = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        files = sorted((HERE / "logs").glob(f"run-{mode}-*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            print("冇 run 記錄")
            return 1
        run = json.loads(files[0].read_text(encoding="utf-8"))
    text = (morning if mode == "morning" else evening_content)(run)
    if not text:
        print("冇嘢好講 —— 唔發")
        return 0
    print(text)
    if "--send" in sys.argv:
        sys.path.insert(0, str(HERE))
        import au_notify
        # 賽事內容 —— Kelvin + Heison（同排程一樣）。
        print("\n送出：", au_notify.push(text, audience="content") or "冇出口")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
