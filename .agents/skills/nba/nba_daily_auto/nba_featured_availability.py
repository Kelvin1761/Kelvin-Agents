"""大細盤精選：開波前對返 Sportsbet，記低原盤有冇被收走。

D32（Kelvin 2027-01-01）起正式精選（包括補位）：收盤**只做資料**，球員有上陣就照 21:00 原線原價計輸贏；
冇上陣（賽果 void）先退注；未有賽果 = 待結算。舊紀錄一齊照新規則重計。
舊口徑（Kelvin 2026-11-17，收咗盤 = 永久作廢不計）只保留畀凍結 forward 評估器、shadow 臂同
``Featured_Availability_Legacy.json``／``Featured_Shadow_Availability_*.json``（`nba_tracking._featured_records`
預設 ``settle_withdrawn=False``）。

每次開波前嘅 odds refresh 之後，逐場對一次：

- ``open``：原線、原邊仲有價。
- ``line_moved``：個球員嗰個項目仲有大細盤，但唔係原線。只係記低，**照計**。
- ``withdrawn``：嗰個球員嗰個項目嘅大細盤成個冇咗（分組補抓成功，同場其他球員同一項目仲有盤）。
  一旦見到就**永久**記低 ``withdrawn_at``，之後盤口返嚟都唔變。
- ``unknown``：成場嗰個項目都冇大細盤，或者搵唔到球員而分組補抓未確認成功，唔下判斷。

只係睇開波前嘅檔：已開波場次嘅 odds 檔會被 refresh 原封不動保留，呢度亦唔會再查。判斷只靠盤口，
完全唔睇賽果。結果寫入當日資料夾嘅 ``Featured_Availability.json``；正式出口（``settle_withdrawn=True``）
只喺紀錄加 ``withdrawn_at``／``withdrawn_note``（「開賽前已收盤，照計」），舊口徑先標 ``void``
（``void_reason = market_withdrawn``）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

FILE = "Featured_Availability.json"
CATEGORY = {"pts": "points", "reb": "rebounds", "ast": "assists", "fg3m": "threes_made"}
WITHDRAWN = "withdrawn"


def _key(pick: dict) -> list:
    return [pick.get("player"), pick.get("market"), float(pick.get("ou_line")), pick.get("side")]


def _line(lines: dict, target: float) -> dict | None:
    for raw, sides in (lines or {}).items():
        try:
            if abs(float(raw) - target) < 1e-9:
                return sides if isinstance(sides, dict) else None
        except (TypeError, ValueError):
            continue
    return None


def classify(odds: dict, pick: dict) -> str:
    """One pick against one freshly scraped ``Sportsbet_Odds_<tag>.json``."""
    category = CATEGORY.get(pick.get("market"), "")
    available = (odds.get("player_props_available_sides") or {}).get(category, {})
    player_lines = available.get(pick.get("player"))
    if player_lines:
        sides = _line(player_lines, float(pick["ou_line"]))
        return "open" if sides and sides.get(pick.get("side")) else "line_moved"
    by_player = (odds.get("player_props_two_way") or {}).get(category)
    if not by_player:
        return "unknown"
    lines = by_player.get(pick.get("player"))
    if not lines:
        capture = odds.get("two_way_capture")
        if not isinstance(capture, dict) or capture.get("group_api") != "ok":
            return "unknown"
        return WITHDRAWN
    sides = _line(lines, float(pick["ou_line"]))
    return "open" if sides and sides.get(pick.get("side")) else "line_moved"


def last_copy(folder: Path, filename: str = FILE) -> Path:
    """`check` 每次寫完正本之後先寫嘅上次結果副本（同資料夾隱藏檔，歸檔時一齊搬）。"""
    return Path(folder) / f".{filename}.last"


def read(folder: Path, filename: str = FILE, *, on_unavailable=None, strict: bool = False) -> dict[str, dict]:
    """冇正本：從來未對過盤（冇副本）= 正常，回 {}；對過盤（有副本）而正本唔見咗 = 資料缺失，
    `strict` 就 raise，否則 `on_unavailable()` 標明，再沿用副本嘅上次結果 —— 唔可以當「從來冇收盤」，
    否則已作廢嘅注會靜靜變返計數。"""
    try:
        data = json.loads((Path(folder) / filename).read_text(encoding="utf-8"))
    except FileNotFoundError:
        try:
            last = json.loads(last_copy(folder, filename).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            last = None
        if strict:
            raise OSError(f"availability_missing:{Path(folder) / filename}")
        if on_unavailable:
            on_unavailable()
        return {tag: entry for tag, entry in last.items() if isinstance(entry, dict)} if isinstance(last, dict) else {}
    except (OSError, ValueError):
        if strict:
            raise
        if on_unavailable:
            on_unavailable()
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ValueError('invalid availability data')
        if on_unavailable:
            on_unavailable()
        return {}
    if any(not isinstance(entry, dict) for entry in data.values()):
        if on_unavailable:
            on_unavailable()
        return {tag: entry for tag, entry in data.items() if isinstance(entry, dict)}
    return data


def withdrawn(folders: Iterable[Path], filename: str = FILE, *, on_unavailable=None, strict: bool = False) -> dict[str, dict]:
    """game_tag → entry, for every pick ever seen withdrawn in any of ``folders``."""
    out: dict[str, dict] = {}
    for folder in folders:
        for tag, entry in read(folder, filename, on_unavailable=on_unavailable, strict=strict).items():
            if isinstance(entry, dict) and entry.get("withdrawn_at"):
                out.setdefault(tag, entry)
    return out


def matches(entry: dict | None, pick: dict) -> bool:
    try:
        return bool(entry) and entry.get("pick") == _key(pick)
    except (TypeError, ValueError):
        return False


def check(folder: Path, picks: Iterable[dict], tags: set[str], *, now: datetime, filename: str = FILE) -> list[dict]:
    """Classify each pending pick of a game in ``tags``; persist; return the newly withdrawn."""
    folder = Path(folder)
    def unavailable():
        raise OSError(f"availability_unavailable:{folder / filename}")

    state = read(folder, filename, on_unavailable=unavailable)
    newly = []
    for pick in picks:
        tag = pick.get("game_tag")
        if tag not in tags:
            continue
        try:
            odds = json.loads((folder / f"Sportsbet_Odds_{tag}.json").read_text(encoding="utf-8"))
            key = _key(pick)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        status = classify(odds, pick)
        entry = state.get(tag) if isinstance(state.get(tag), dict) else None
        if entry is None or entry.get("pick") != key:
            entry = {"pick": key, "checks": []}
        entry["checks"] = (entry.get("checks") or [])[-20:] + [{"at": now.isoformat(), "status": status}]
        entry["last_status"] = status
        if status == WITHDRAWN and not entry.get("withdrawn_at"):
            entry["withdrawn_at"] = now.isoformat()
            newly.append({**pick, "withdrawn_at": entry["withdrawn_at"]})
        state[tag] = entry
    if state:
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        # 先寫正本、後寫副本（都係 tmp＋atomic replace）。兩者之間中斷 = 正本已在、副本舊或冇，
        # 下次 `read` 照讀正本、`check` 照寫返兩份，自己會好返；正本寫失敗就連副本都唔寫，
        # 下次同之前一樣重試。只有正本之後真係唔見咗（副本在）先會被 `read` 當資料缺失。
        for target in (folder / filename, last_copy(folder, filename)):
            temp = target.with_name(target.name + ".tmp")
            temp.write_text(text, encoding="utf-8")
            temp.replace(target)
    return newly


def message(target_date: str, picks: list[dict]) -> str:
    from nba_engine.featured import describe
    lines = [f"ℹ️ NBA {target_date} 大細盤精選：Sportsbet 開賽前已收盤，照計"]
    lines += [f"{str(p.get('game_tag', '')).replace('_', '@')}｜{describe({**p, 'stat': p.get('stat') or ''})}"
              for p in picks]
    lines.append("紀錄同 ROI 照 21:00 原線原價計輸贏；球員冇上陣先退注。原盤搵唔到就唔好換線或者用 N+ 代替。")
    return "\n".join(lines)
