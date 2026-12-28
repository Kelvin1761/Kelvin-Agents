"""大細盤精選（EXP-20261110-01）嘅 Telegram 文字：21:00 紙上盤 card 同覆盤結果。

精選本身喺 `nba_engine.featured` 計、寫入每場 sidecar（同報告 SHA 綁定）；dashboard 嘅
`featured_records` 用同一個 `daily_top`。呢度淨係將兩樣嘢變成文字。覆盤只報中／唔中，
唔報 ROI —— AGENTS.md：ROI 一律經統一板（`wongchoi_roi`），唔准喺各旺財訊息另加 ROI 段。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from nba_engine.featured import (BACKFILL_RULES, NEW_BASE_LABEL, NEW_BASE_TOOLTIP, daily_top, describe,
                                 official_card_fields)

HEADER_NOTE = "前向測試 EXP-20261110-01：未證實賺錢，唔好落真錢。每場一注、每日最多 10 注。"
HOW_TO_FIND = ("Sportsbet 搵法：Basketball → NBA → 揀返場波 → All → 展開 Player Points／Rebounds／Assists／"
               "Three Point Markets → 搵「球員名 - 項目」→ 揀 Over／Under。")
PRICE_NOTE = "報價係 21:00 發佈快照，唔係即時可投注確認；盤口之後可能停開／移除。搵唔到原盤就跳過，唔好換線或用 N+ 代替 Under。"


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


def _line(i: int, pick: dict) -> str:
    ev = f"｜模型 EV {pick['ev'] * 100:+.1f}%" if "ev" in pick else ""
    return (f"{i}. {pick['game_tag'].replace('_', '@')}｜{describe(pick)} @{pick['price']:g}{'（補位）' if pick.get('rule') in BACKFILL_RULES else ''}\n"
            f"   模型 {pick['p_model'] * 100:.0f}% 對 市場 {pick['p_fair'] * 100:.0f}%（{pick['edge'] * 100:+.1f}pp）{ev}")


def card(target_date: str, picks: list[dict], *, trial=False) -> str:
    lines = [f"⭐ NBA 大細盤精選（紙上盤）｜{target_date}", HEADER_NOTE]
    if trial or any("official_source" in p for p in picks):
        lines.append(f"{NEW_BASE_LABEL}｜{NEW_BASE_TOOLTIP}")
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
        shown = ("Sportsbet 收咗盤，作廢不計" if r.get("void_reason") == "market_withdrawn"
                 else "作廢" if actual == "void" else ("待結算" if actual is None else f"實際 {actual:g}"))
        out.append(f"{mark.get(r.get('state'), '⏳')} {describe({**leg, 'stat': leg.get('stat') or ''})}"
                   f" @{r['odds']:g}（{shown}）")
    won = sum(r.get("state") == "won" for r in rows)
    lost = sum(r.get("state") == "lost" for r in rows)
    void = sum(r.get("state") == "void" for r in rows)
    return "\n".join([f"⭐ 大細盤精選（紙上盤）：{len(rows)} 注｜中 {won}｜未中 {lost}"
                      + (f"｜作廢 {void}" if void else ""), *out])
