"""Evidence checks for captured/displayed prices; never used by scoring."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import datetime
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo("Australia/Sydney")
NO_PLACE_MAX_RUNNERS = 4  # 澳洲 ≤4 匹冇位置盤（Sportsbet 唔開 Fixed Place）


def runner_priced(horse: object, field_size: int) -> bool:
    """一匹馬喺該場算唔算有齊應有賠率；澳洲 ≤4 匹只要獨贏，否則要贏＋位。"""
    if not isinstance(horse, dict) or not valid_price(horse.get("market_win_odds")):
        return False
    if field_size <= NO_PLACE_MAX_RUNNERS:
        return True
    return valid_price(horse.get("market_place_odds"))


def valid_price(value: object) -> bool:
    if isinstance(value, bool):
        return False
    try:
        price = float(value)
    except (ValueError, TypeError, OverflowError):
        return False
    return math.isfinite(price) and price > 1.0


def has_prices(prices: object, field_size: int | None = None) -> bool:
    """A timestamp/empty object does not prove that any prices were captured.

    `field_size` = Racecard 出賽馬數（唔好用快照記錄數：快照只記有價嘅馬）。≤NO_PLACE_MAX_RUNNERS 匹
    冇位置盤，有獨贏價就算（2026-11-29 Sunshine Coast R2 4 匹，快照永遠贏位唔齊 → odds-snapshot
    partial → 成個 run 重試三次）。唔知馬數就照舊要贏＋位。"""
    if not isinstance(prices, dict):
        return False
    win_only = field_size is not None and 0 < field_size <= NO_PLACE_MAX_RUNNERS
    return any(
        isinstance(pair, (list, tuple)) and len(pair) == 2
        and valid_price(pair[0]) and (win_only or valid_price(pair[1]))
        for pair in prices.values()
    )


def snapshot_day(key: object) -> str | None:
    raw, separator, tag = str(key).partition("|")
    if not separator or tag not in {"analysis", "morning-refresh", "morning-rebuild"}:
        return None
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        return None
    # Historical naive keys were written in Sydney local time.
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(SYDNEY)
    return stamp.date().isoformat()


def has_snapshot(snapshots: object, *, day: str | None = None, field_size: int | None = None) -> bool:
    return isinstance(snapshots, dict) and any(
        snapshot_day(key) is not None
        and (day is None or snapshot_day(key) == day)
        and has_prices(prices, field_size)
        for key, prices in snapshots.items()
    )


def _venue_norm(value: object) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _au_meeting_race_counts(
    payload: dict,
    day: str | None = None,
    abandoned: Iterable[str] = (),
) -> dict[str, list[tuple[object, int, int]]]:
    """每個（未取消嘅）AU meeting 逐場計算 `(race_number, priced, total)`。"""
    # abandoned 項目可以係 "venue" 或者 "YYYY-MM-DD|venue"（有日期就只豁免嗰日）
    abandoned_any, abandoned_dated = set(), set()
    for item in abandoned or ():
        text = str(item or "").strip()
        if "|" in text:
            date, venue = text.split("|", 1)
            abandoned_dated.add((date.strip(), _venue_norm(venue)))
        elif text:
            abandoned_any.add(_venue_norm(text))
    per_meeting: dict[str, list[tuple[object, int, int]]] = {}
    for meeting in payload.get("meetings") or []:
        if str(meeting.get("region") or "").upper() != "AU":
            continue
        if day and meeting.get("date") != day:
            continue
        venue_key = _venue_norm(meeting.get("venue"))
        if venue_key in abandoned_any or (str(meeting.get("date")), venue_key) in abandoned_dated:
            continue
        key = f"{meeting.get('date')}|{meeting.get('venue')}"
        entry = (payload.get("races") or {}).get(key) or {}
        listing = (entry.get("races_by_analyst") or {}).get("auto")
        if listing is None:
            listing = [race for races in (entry.get("races_by_analyst") or {}).values()
                       if isinstance(races, list) for race in races]
        seen, counts = set(), []
        for race in listing:
            number = race.get("race_number")
            if number in seen:
                continue
            seen.add(number)
            horses = race.get("horses") or []
            priced = sum(runner_priced(h, len(horses)) for h in horses)
            counts.append((number, priced, len(horses)))
        per_meeting[key] = counts
    return per_meeting


def split_unopened_markets(
    payload: dict,
    day: str | None = None,
    *,
    abandoned: Iterable[str] = (),
    started: Callable[[str, object], bool] = lambda key, number: False,
    identity_missed: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """→ (真問題, 市場未開嘅場次)。系統升級第二輪第 4 項（2026-11-25）。

    一個場次**每一場**都 0 匹有價，而同一次 run 有其他 AU 場次全部有價（證明抓價冇壞）
    = Sportsbet 未開盤（22:00 晚更睇下一日、或者細郊區場根本冇定額盤）。呢啲唔係 run 失敗，
    以前每次都令 run 變 partial、AU 30 日 SLO 跌到 61%。其他（部分有價、或者冇一個場次有價）照舊係真問題。

    `started(key, 場次)`：已證實開跑嘅場次唔計 —— 開跑後唔會再有賽前價，重做成個 run 都補唔到（2026-12-23 Wangaratta R2）。

    `identity_missed`（"日期|場地"，由 `sb_http_fetch.HttpFetcher.identity_missed` 嚟）：抓價嗰陣
    AllRacing 有同日同場號但場名身份配唔到，或者當日有其他澳洲場次但完全冇呢個馬場（I395）。呢啲 0 價係我哋配唔到，**永遠唔當未開盤**，照報真問題（I353）。
    """
    per_meeting = _au_meeting_race_counts(payload, day, abandoned)
    missed = set()
    for item in identity_missed:
        parts = str(item).split("|", 2)
        if len(parts) >= 2:
            missed.add((parts[0].strip(), _venue_norm(parts[1]), parts[2] if len(parts) > 2 else ""))

    def identity_miss(key, number=None):
        d, _, v = key.partition("|")
        return any(md == d and mv == _venue_norm(v) and
                   (not race or race == "R?" or number is None or race == f"R{number}")
                   for md, mv, race in missed)
    issues = [
        f"{key} R{number}: dashboard win/place odds {priced}/{total} runners"
        for key, races in per_meeting.items()
        for number, priced, total in races
        if (not total or priced < total) and not started(key, number)
    ]
    # 「抓價冇壞」嘅證據要有一場 >4 匹（贏＋位都齊）；淨係細場獨贏齊唔證明位置價抓得到
    fully_priced = [
        k for k, races in per_meeting.items()
        if races and all(priced == total and total for _, priced, total in races)
        and any(total > NO_PLACE_MAX_RUNNERS for _, _, total in races)
    ]
    def no_prices(key):
        entry = (payload.get("races") or {}).get(key) or {}
        analysts = entry.get("races_by_analyst") or {}
        listing = analysts.get("auto")
        if listing is None:
            listing = [race for races in analysts.values() if isinstance(races, list) for race in races]
        return not any(valid_price(h.get(field)) for race in listing
                       for h in (race.get("horses") or []) if isinstance(h, dict)
                       for field in ("market_win_odds", "market_place_odds"))

    unopened = (
        sorted(k for k, races in per_meeting.items()
               if races and all(priced == 0 for _, priced, _ in races) and no_prices(k)
               and not identity_miss(k))
        if fully_priced else []
    )
    real = [f"{k}: Sportsbet 場名身份配唔到（唔係未開盤）" for k in sorted(per_meeting)
            if any(identity_miss(k, number) and (not total or priced < total)
                   and not started(k, number) for number, priced, total in per_meeting[k])]
    real += [i for i in issues if i.split(" R", 1)[0] not in unopened]
    return real, unopened


def dashboard_odds_issues(
    payload: dict,
    day: str | None = None,
    *,
    abandoned: Iterable[str] = (),
) -> list[str]:
    """Check the values actually transported to AU horse cards, per race."""
    issues = []
    for key, races in _au_meeting_race_counts(payload, day, abandoned).items():
        for number, priced, total in races:
            if not total or priced < total:
                issues.append(f"{key} R{number}: dashboard win/place odds {priced}/{total} runners")
    return issues


# ---------------------------------------------------------------- 快照有冇入錯場
# 2026-11-21：raceId 清單亂序令 25 個場次嘅早更賠率入錯場（Cranbourne R1 攞咗 R2 嘅價），
# 落注單印錯價、ROI 用錯價結算。寫快照（`record_odds_from_cache`）、揀價（`au_betting.odds_at`）
# 同健康檢查**一律用呢個判斷**，唔好各自寫一套。
MAX_OUTSIDE_FIELD = 1        # 遲退出馬可能仲有價，容許 1 匹唔喺名單
MATCH_OTHER = 0.15           # 同另一場分析時嘅贏賠中位 |log 比| 細過呢個 = 「明顯似另一場」
FAR_FROM_OWN = 0.40          # 同自己嗰場分析時嘅贏賠中位 |log 比| 大過呢個 = 「唔似自己」


def field_numbers(folder, race) -> set | None:
    """Racecard 嘅出賽馬號；冇 Racecard → None（唔判）。"""
    import re
    from pathlib import Path
    files = sorted(Path(folder).glob(f"* Race {race} Racecard.md"))
    if not files:
        return None
    text = files[0].read_text(encoding="utf-8", errors="replace")
    numbers = {int(n) for n in re.findall(r"^(\d+)\.\s+\S", text, re.M)}
    return numbers or None


def starter_count(folder, race) -> int | None:
    """Racecard 嘅實際出賽馬數（剔走 `status:Scratched`）；冇 Racecard → None。

    `field_numbers` 包埋退出馬（outside_field 要容許遲退出馬仲有價），所以唔可以用佢判斷「≤4 匹冇位置盤」：
    2026-11-29 Sunshine Coast R2 Racecard 列 8 匹、4 匹退出，實際 4 匹出賽。"""
    import re
    from pathlib import Path
    files = sorted(Path(folder).glob(f"* Race {race} Racecard.md"))
    if not files:
        return None
    try:
        text = files[0].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None                      # 讀唔到 → 唔知馬數，沿用贏＋位齊嘅舊判定
    lines = re.findall(r"^\d+\.\s+\S.*$", text, re.M)
    return sum("status:scratched" not in line.lower() for line in lines) or None


def win_prices(prices: object) -> dict:
    out = {}
    for num, pair in (prices or {}).items() if isinstance(prices, dict) else ():
        if isinstance(pair, (list, tuple)) and pair and valid_price(pair[0]):
            try:
                out[int(num)] = float(pair[0])
            except (TypeError, ValueError):
                continue
    return out


def _distance(a: dict, b: dict) -> float | None:
    common = [n for n in a if n in b]
    if len(common) < 5:
        return None
    logs = sorted(abs(math.log(a[n] / b[n])) for n in common)
    mid = len(logs) // 2
    return logs[mid] if len(logs) % 2 else (logs[mid - 1] + logs[mid]) / 2


def outside_field(prices: object, field: set | None) -> str | None:
    """**硬證據**：有 > MAX_OUTSIDE_FIELD 匹馬號唔喺出賽名單 → 原因；否則 None。
    呢個先可以自動跳過快照（寫入時唔寫、揀價時唔揀）。"""
    wins = win_prices(prices)
    if not wins or not field:
        return None
    outside = sorted(set(wins) - set(field))
    if len(outside) > MAX_OUTSIDE_FIELD:
        return f"馬號唔喺出賽名單：{outside}"
    return None


def snapshot_problem(prices: object, race, *, field: set | None, references: dict) -> str | None:
    """呢個快照係咪屬於 `race`？唔屬於 → 原因；睇唔出 → None。

    `references` = {場號: 嗰場分析時（最早）快照嘅價}。兩個條件：
      1. 硬證據 `outside_field`；
      2. **軟證據**：價錢明顯似同場另一場（< MATCH_OTHER，≥ 5 匹共同）而唔似自己（> FAR_FROM_OWN）。
         真嘅大市場變動都會觸發（實測 2026-10-04 Ballina R7），所以軟證據**只報警，唔自動跳過**。
    """
    hard = outside_field(prices, field)
    if hard:
        return hard
    wins = win_prices(prices)
    if not wins:
        return None
    own_key = str(race)
    own_ref = win_prices(references.get(own_key))
    own = _distance(wins, own_ref) if own_ref else None
    if own is None or own <= FAR_FROM_OWN:
        return None
    best, best_d = None, None
    for key, ref in references.items():
        if str(key) == own_key:
            continue
        d = _distance(wins, win_prices(ref))
        if d is not None and (best_d is None or d < best_d):
            best, best_d = key, d
    if best_d is not None and best_d < MATCH_OTHER:
        return f"價錢似 R{best}（{best_d:.2f}）唔似自己（{own:.2f}）"
    return None


def reference_snapshots(history: dict) -> dict:
    """{場號: 最早快照嘅價}（通常係晚更分析時，當時直接由該場 Formguide 寫入）。"""
    out = {}
    for race, snaps in (history or {}).items():
        if isinstance(snaps, dict) and snaps:
            out[str(race)] = snaps[sorted(snaps)[0]]
    return out


def misfiled_snapshots(folder, history: dict) -> list[tuple[str, str, str]]:
    """全場次掃描 → [(場號, 快照 key, 原因)]，唔計每場最早嗰個（佢就係參考）。"""
    refs = reference_snapshots(history)
    found = []
    for race, snaps in (history or {}).items():
        if not isinstance(snaps, dict):
            continue
        field = field_numbers(folder, race)
        for key in sorted(snaps)[1:]:
            reason = snapshot_problem(snaps[key], race, field=field, references=refs)
            if reason:
                found.append((str(race), key, reason))
    return found
