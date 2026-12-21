"""大細盤精選（EXP-20261110-01）嘅 Telegram 文字：21:00 紙上盤 card 同覆盤結果。

精選本身喺 `nba_engine.featured` 計、寫入每場 sidecar（同報告 SHA 綁定）；dashboard 嘅
`featured_records` 用同一個 `daily_top`。呢度淨係將兩樣嘢變成文字。覆盤只報中／唔中，
唔報 ROI —— AGENTS.md：ROI 一律經統一板（`wongchoi_roi`），唔准喺各旺財訊息另加 ROI 段。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from nba_engine.featured import daily_top, describe

HEADER_NOTE = "前向測試 EXP-20261110-01：未證實賺錢，唔好落真錢。每場一注、每日最多 10 注。"
MORNING_HEADER_NOTE = "21:00 未開盤場次，朝早首次見盤補揀（試上線・forward 監察中，未證實賺錢，唔好落真錢）。"
HOW_TO_FIND = ("Sportsbet 搵法：Basketball → NBA → 揀返場波 → All → 展開 Player Points／Rebounds／Assists／"
               "Three Point Markets → 搵「球員名 - 項目」→ 揀 Over／Under。")
PRICE_NOTE = "報價係 21:00 發佈快照，唔係即時可投注確認；盤口之後可能停開／移除。搵唔到原盤就跳過，唔好換線或用 N+ 代替 Under。"
MORNING_PRICE_NOTE = "報價係朝早補揀時首次見盤快照，唔係即時可投注確認；盤口之後可能停開／移除。搵唔到原盤就跳過，唔好換線或用 N+ 代替 Under。"


def _sidecar_picks(sidecars: list[tuple[str, Path]]) -> list[dict]:
    picks, baseline = [], []
    for tag, sidecar in sidecars:
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for pick in payload.get("featured") or []:
            if isinstance(pick, dict) and isinstance(pick.get("edge"), (int, float)):
                picks.append({**pick, "game_tag": tag})
        for pick in payload.get("featured_v1_shadow", payload.get("featured")) or []:
            if isinstance(pick, dict) and isinstance(pick.get("edge"), (int, float)):
                baseline.append({**pick, "game_tag": tag})
    allowed = {p["game_tag"] for p in daily_top(baseline)}
    return daily_top([p for p in picks if p["game_tag"] in allowed])


def snapshot_picks(snapshot: Path) -> list[dict]:
    """Per game, use the first valid production snapshot (including partial), then apply the day cap.

    Falls back to reading ``snapshot`` directly when it has no production manifest (e.g. unit fixtures).
    """
    snapshot = Path(snapshot)
    manifest_path = snapshot / "manifest.json"
    if snapshot.parent.name == "_prediction_snapshots" and manifest_path.is_file():
        try:
            current = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = None
        if isinstance(current, dict) and current.get("snapshot_role") == "production" and current.get("target_date"):
            target_date = current["target_date"]
            current_created = str(current.get("created_at") or "")
            candidates = []
            for path in sorted(snapshot.parent.glob("*")):
                mpath = path / "manifest.json"
                if not mpath.is_file():
                    continue
                try:
                    meta = json.loads(mpath.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if (
                    not isinstance(meta, dict)
                    or meta.get("snapshot_role") != "production"
                    or meta.get("target_date") != target_date
                    or meta.get("append_only") is not True
                ):
                    continue
                created = str(meta.get("created_at") or "")
                if current_created and created > current_created:
                    continue
                candidates.append((created, path.name, path, meta))
            candidates.sort(key=lambda row: (row[0], row[1]))
            first_sidecars: dict[str, Path] = {}
            for _created, _name, path, meta in candidates:
                blocked = set(meta.get("blocked_game_tags") or [])
                for tag in meta.get("game_tags") or []:
                    if tag in first_sidecars or tag in blocked:
                        continue
                    sc = path / f"Game_{tag}_Full_Analysis.md.market_legs.json"
                    if sc.is_file():
                        first_sidecars[tag] = sc
            if first_sidecars:
                return _sidecar_picks(sorted(first_sidecars.items()))
    sidecars = [
        (p.name[len("Game_"):-len("_Full_Analysis.md.market_legs.json")], p)
        for p in sorted(snapshot.glob("Game_*_Full_Analysis.md.market_legs.json"))
    ]
    return _sidecar_picks(sidecars)


def _line(i: int, pick: dict) -> str:
    return (f"{i}. {pick['game_tag'].replace('_', '@')}｜{describe(pick)} @{pick['price']:g}\n"
            f"   模型 {pick['p_model'] * 100:.0f}% 對 市場 {pick['p_fair'] * 100:.0f}%（{pick['edge'] * 100:+.1f}pp）")


def card(target_date: str, picks: list[dict]) -> str:
    lines = [f"⭐ NBA 大細盤精選（紙上盤）｜{target_date}", HEADER_NOTE, ""]
    if not picks:
        lines.append("今晚冇大細盤精選符合條件（亦可能係 Sportsbet 未開盤）。")
    else:
        lines += [_line(i, p) for i, p in enumerate(picks, 1)]
        lines += ["", PRICE_NOTE, HOW_TO_FIND, "Dashboard：NBA →「⭐ 大細盤精選」分頁（有直達 Sportsbet 連結、紀錄同累計表現）。"]
    return "\n".join(lines)


def morning_card(target_date: str, picks: list[dict]) -> str:
    """Morning supplement content card (EXP-20261221-07); callers only send when picks is non-empty."""
    lines = [f"⭐ 大細盤精選・朝早補揀｜{target_date}", MORNING_HEADER_NOTE, ""]
    lines += [_line(i, p) for i, p in enumerate(picks, 1)]
    lines += ["", MORNING_PRICE_NOTE, HOW_TO_FIND,
              "Dashboard：NBA →「⭐ 大細盤精選」分頁（標示「朝早補揀」；21:00 已出注單凍結不變）。"]
    return "\n".join(lines)


def postgame_lines(target_date: str, records: Iterable[dict[str, Any]]) -> str | None:
    rows = [r for r in records if r.get("day") == target_date and r.get("tracking_kind") == "featured"]
    if not rows:
        return None
    mark = {"won": "✅", "lost": "❌", "void": "➖", "pending": "⏳"}
    out = []
    for r in rows:
        leg = (r.get("legs") or [{}])[0]
        actual = leg.get("actual")
        shown = ("Sportsbet 收咗盤，作廢不計" if r.get("void_reason") == "market_withdrawn"
                 else "作廢" if actual == "void" else ("待結算" if actual is None else f"實際 {actual:g}"))
        slot_note = "（朝早補揀）" if r.get("slot") == "morning_supplement" else ""
        out.append(f"{mark.get(r.get('state'), '⏳')} {describe({**leg, 'stat': leg.get('stat') or ''})}"
                   f" @{r['odds']:g}（{shown}）{slot_note}")
    won = sum(r.get("state") == "won" for r in rows)
    lost = sum(r.get("state") == "lost" for r in rows)
    void = sum(r.get("state") == "void" for r in rows)
    return "\n".join([f"⭐ 大細盤精選（紙上盤）：{len(rows)} 注｜中 {won}｜未中 {lost}"
                      + (f"｜作廢 {void}" if void else ""), *out])
