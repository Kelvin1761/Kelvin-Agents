"""大細盤精選（EXP-20261110-01）嘅 Telegram 文字：21:00 紙上盤 card 同覆盤結果。

精選本身喺 `nba_engine.featured` 計、寫入每場 sidecar（同報告 SHA 綁定）；dashboard 嘅
`featured_records` 用同一個 `daily_top`。呢度淨係將兩樣嘢變成文字。覆盤只報中／唔中，
唔報 ROI —— AGENTS.md：ROI 一律經統一板（`wongchoi_roi`），唔准喺各旺財訊息另加 ROI 段。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from nba_engine.featured import (BACKFILL_RULES, absence_fallback, daily_top, describe,
                                 fallback_reason, official_card_fields, trial_badge)

HEADER_NOTE = "前向測試 EXP-20261110-01：未證實賺錢，唔好落真錢。每場一注、每日最多 10 注。"
HOW_TO_FIND = ("Sportsbet 搵法：Basketball → NBA → 揀返場波 → All → 展開 Player Points／Rebounds／Assists／"
               "Three Point Markets → 搵「球員名 - 項目」→ 揀 Over／Under。")
PRICE_NOTE = "報價按每場首次發佈嘅快照凍結，唔係即時可投注確認；盤口之後可能停開／移除。搵唔到原盤就跳過，唔好換線或用 N+ 代替 Under。"


def snapshot_picks(snapshot: Path, *, errors: list[str] | None = None) -> list[dict]:
    """Every game's featured pick in this snapshot, then the same-day cap.

    errors：傳入 list 就記低讀唔到嘅 sidecar 檔名（照舊跳過嗰場，結果唔變）；呼叫者用嚟分辨
    「內容真係變咗」定「短暫讀失敗少咗場」。
    """
    picks, baseline = [], []
    for sidecar in sorted(Path(snapshot).glob("Game_*_Full_Analysis.md.market_legs.json")):
        tag = sidecar.name[len("Game_"):-len("_Full_Analysis.md.market_legs.json")]
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if errors is not None:
                errors.append(sidecar.name)
            continue
        payload = official_card_fields(payload)
        for pick in payload.get("featured") or []:
            if isinstance(pick, dict) and isinstance(pick.get("edge"), (int, float)):
                picks.append({**pick, "game_tag": tag})
        if not payload.get("featured"):
            try:  # 補位壞欄位只可以唔出嗰注，唔可以拖冧成張卡
                for pick in payload.get("featured_backfill") or []:
                    row = {**pick, "game_tag": tag}
                    _line(1, row)
                    float(row["edge"])
                    picks.append(row)
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        for pick in payload.get("featured_v1_shadow", payload.get("featured")) or []:
            if isinstance(pick, dict) and isinstance(pick.get("edge"), (int, float)):
                baseline.append({**pick, "game_tag": tag})
    allowed = {p["game_tag"] for p in daily_top(baseline)}
    return daily_top([p for p in picks if p["game_tag"] in allowed])


def published_picks(root, day, manifest, *, errors, bases, records=None):
    """Read the same first-publication records as the dashboard and settlement.

    records：傳入 list 就抄低當日原始紀錄（落注價封存用，I429）；張卡內容唔變。"""
    from services.nba_tracking import export_tracking
    expected = set(manifest.get("game_tags") or [])
    if (not expected or manifest.get("snapshot_role") != "production" or manifest.get("target_date") != day
            or expected.intersection(manifest.get("blocked_game_tags") or [])):
        raise ValueError("not a production card for this date")
    data = export_tracking(root, cards_only=True, target_date=day, official_featured=True, settle_withdrawn=True)
    if data.get("status") not in ("valid", "stale") or data.get("target_date") != day:
        raise ValueError("published featured tracking unavailable")
    errors.extend(sorted(expected - set(data["featured_published_tags"])))
    errors.extend(w for w in data.get("warnings", []) if w.startswith((
        "publication_read_warning:", "featured_backfill_unavailable:", "settlement_unavailable:")))
    bases.update(data.get("featured_bases", {}).get(day, {}))
    picks = []
    for record in data["featured_records"]:
        if record["day"] != day:
            continue
        if records is not None:
            records.append(record)
        leg, = record["legs"]
        fields = ("game_tag", "rule", "p_model", "p_fair", "edge", "ev", "official_source", "official_reason",
                  "absence_status")                 # 最後一個只喺 WC_NBA_ABSENCE_BASE=1 嘅紀錄先有
        picks.append({**leg, **{key: record[key] for key in fields if key in record}, "price": record["odds"]})
    return daily_top(picks)


def _line(i: int, pick: dict) -> str:
    ev = f"｜模型 EV {pick['ev'] * 100:+.1f}%" if pick.get("ev") is not None else ""
    return (f"{i}. {pick['game_tag'].replace('_', '@')}｜{describe(pick)} @{pick['price']:g}{'（補位）' if pick.get('rule') in BACKFILL_RULES else ''}\n"
            f"   模型 {pick['p_model'] * 100:.0f}% 對 市場 {pick['p_fair'] * 100:.0f}%（{pick['edge'] * 100:+.1f}pp）{ev}")


def card(target_date: str, picks: list[dict], *, trial=False, bases=None) -> str:
    lines = [f"⭐ NBA 大細盤精選（紙上盤）｜{target_date}", HEADER_NOTE]
    badge = trial_badge(picks)
    if badge:
        lines.append(f"{badge['label']}｜{badge['tooltip']}")
    fallbacks = {tag: base.get("reason") or fallback_reason(None) for tag, base in (bases or {}).items() if base["source"] == "legacy"}
    for p in picks:
        if p.get("official_source") == "legacy":
            fallbacks.setdefault(p["game_tag"], fallback_reason(p.get("official_reason")))
    lines.extend(f"{tag.replace('_', '@')} 退回舊底：{reason}" for tag, reason in sorted(fallbacks.items()))
    # EXP-20261231-01：開關開咗、呢場退返現行新底 → 寫明用緊現行新底同原因（開關關住永遠冇呢行）
    current = {tag: base["absence_reason"] for tag, base in (bases or {}).items()
               if base.get("source") == "new_base" and base.get("absence_reason")}
    for p in picks:
        if (why := absence_fallback([p])):
            current.setdefault(p["game_tag"], why)
    lines.extend(f"{tag.replace('_', '@')} {reason}" for tag, reason in sorted(current.items()))
    lines.append("")
    if not picks:
        lines.append("今晚冇大細盤精選符合條件（亦可能係 Sportsbet 未開盤）。")
    else:
        lines += [_line(i, p) for i, p in enumerate(picks, 1)]
        lines += ["", PRICE_NOTE, HOW_TO_FIND, "Dashboard：NBA →「⭐ 大細盤精選」分頁（有直達 Sportsbet 連結、紀錄同累計表現）。"]
    return "\n".join(lines)


def postgame_lines(target_date: str, records: Iterable[dict[str, Any]]) -> str | None:
    rows = [r for r in records if r.get("day") == target_date and r.get("tracking_kind") in ("featured", "featured_backfill")]
    if not rows:
        return None
    mark = {"won": "✅", "lost": "❌", "void": "➖", "pending": "⏳"}
    out = []
    for r in rows:
        leg = (r.get("legs") or [{}])[0]
        actual = leg.get("actual")
        shown = ("Sportsbet 收咗盤，作廢不計" if r.get("void_reason") == "market_withdrawn"   # 舊口徑紀錄
                 else "作廢" if actual == "void" else ("待結算" if actual is None else f"實際 {actual:g}"))
        if r.get("withdrawn_at") and r.get("void_reason") != "market_withdrawn":
            shown = f"{shown}；開賽前已收盤，照計"
        out.append(f"{mark.get(r.get('state'), '⏳')} {describe({**leg, 'stat': leg.get('stat') or ''})}"
                   f" @{r['odds']:g}（{shown}）")
    won = sum(r.get("state") == "won" for r in rows)
    lost = sum(r.get("state") == "lost" for r in rows)
    void = sum(r.get("state") == "void" for r in rows)
    return "\n".join([f"⭐ 大細盤精選（紙上盤）：{len(rows)} 注｜中 {won}｜未中 {lost}"
                      + (f"｜作廢 {void}" if void else ""), *out])
