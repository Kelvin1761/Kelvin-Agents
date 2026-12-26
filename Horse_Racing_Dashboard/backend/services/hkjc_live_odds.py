"""每次由已發佈快照出版時，重讀 HKJC 獨贏／位置價（淨係顯示，唔入評分）。

快照入面嘅價係重新評分嗰刻嘅價；即場重發只會用返快照，所以唔重讀就永遠停喺早段價。
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from services.hkjc_jackpot_display import HK, _instant, _same_venue, _folder_matches, _venue
from services.parser_hkjc import prerace_odds, _parse_race_header


def _names(folder, number, day, venue):
    logic = json.loads((folder / f"Race_{number}_Logic.json").read_text(encoding="utf-8"))
    context = logic.get("race_analysis") or {}
    if ((context.get("race_date") and context["race_date"] != day)
            or (context.get("venue") and not _same_venue(context["venue"], venue))
            or (context.get("race_number") and str(context["race_number"]) != str(number))):
        raise ValueError("Logic 場次身份矛盾")
    return {int(n): str(h.get("horse_name") or "") for n, h in logic["horses"].items()}


def validated_odds_for_folder(folder, number, horses, *, day=None, venue=None, history=None, now=None):
    """Validate folder, history and horse identities before attaching any prices."""
    try:
        import re
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})[_ ](.+?)(?:\s*\((?:Kelvin|Heison)\))?', folder.name)
        if not match:
            raise ValueError("資料夾名稱唔符合場次")
        day = day or match[1]
        venue = venue or match[2]
        if not _folder_matches(folder, day, _venue(venue)):
            raise ValueError("資料夾場次唔符")
        if history is None:
            history = json.loads((folder / 'HKJC_Odds_History.json').read_text(encoding='utf-8'))
        if history.get('platform') != 'hkjc' or history.get('date') != day or not _same_venue(history.get('venue'), venue):
            raise ValueError('賠率場次唔符')
        if history.get('venue_code') and history['venue_code'] != ('ST' if _venue(venue) == '沙田' else 'HV'):
            raise ValueError('賠率場地代碼矛盾')
        reports = [p for p in folder.glob('*Race*_Auto_Analysis.md')
                   if (m := re.search(r'Race[_\s]+(\d+)', p.name)) and int(m.group(1)) == int(number)]
        for report in reports:
            text = report.read_text(encoding="utf-8")
            header = _parse_race_header(text)
            headings = "\n".join(line for line in text.splitlines() if line.lstrip().startswith("#"))
            dates = re.findall(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", headings.split("\n", 1)[0])
            if ((header.get("race_number") and header["race_number"] != int(number))
                    or (header.get("venue") and not _same_venue(header["venue"], venue))
                    or any(date != day for date in dates)):
                raise ValueError("分析報告場次身份矛盾")
        odds, at = prerace_odds(history, number, now=now)
        field = {h['horse_number']: h['horse_name'] for h in horses}
        names = _names(folder, number, day, venue)
        if not odds or not at:
            return {}, None
        if (len(field) != len(horses) or not set(odds) <= set(field)
                or not set(field) <= set(names)
                or any(not field[n] or names.get(n) != field[n] for n in field)):
            raise ValueError('馬匹身份唔符')
        return odds, at
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"   ⚠️ {folder} R{number} 賠率冇更新（{type(exc).__name__}: {exc}）")
        return {}, None


def _refresh_race(race, folder, history, day, venue, now):
    if race.get('venue') and not _same_venue(race['venue'], venue):
        raise ValueError('場次場地矛盾')
    horses = race['horses']
    odds, at = validated_odds_for_folder(folder, race['race_number'], horses, day=day, venue=venue, history=history, now=now)
    if not odds:
        return
    published = [h['market_odds_captured_at'] for h in horses if h.get('market_odds_captured_at')]
    if published and _instant(at) <= max(map(_instant, published)):
        return
    for horse in horses:
        win, place = odds.get(horse['horse_number'], (None, None))
        horse['market_win_odds'], horse['market_place_odds'] = win, place
        horse['market_odds_captured_at'] = at if win or place else None


def refresh_odds(data, discover, *, now=None):
    """今日同之後嘅賽日先更新；身份對唔上或者檔案壞咗就留返快照嗰個價同時間。"""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(HK).date().isoformat()
    cards = []
    for key, entry in (data.get("races") or {}).items():
        meeting = entry.get('meeting') or {}
        day, venue = meeting.get('date'), meeting.get('venue')
        if str(meeting.get('region') or '').lower() != 'hkjc' or str(day) < today:
            continue
        parts = key.split('|', 1)
        outer = [m for m in data.get('meetings', []) if m.get('date') == day and _same_venue(m.get('venue'), venue)
                 and str(m.get('region') or '').lower() == 'hkjc']
        if len(parts) == 2 and parts[0] == day and _same_venue(parts[1], venue) and len(outer) == 1:
            cards.append(entry)
    try:
        local = list(discover()) if cards else []
    except OSError as exc:
        print(f"   ⚠️ 賠率冇更新（搜尋場次失敗：{exc}）")
        return
    for entry in cards:
        day, venue = entry["meeting"]["date"], entry["meeting"].get("venue")
        found = [m for m in local if getattr(m.region, "value", m.region) == "hkjc" and m.date == day and _same_venue(m.venue, venue)]
        if len(found) != 1:
            continue
        for analyst, races in (entry.get("races_by_analyst") or {}).items():
            try:
                folder = Path(found[0].folder_paths[analyst])
                history = json.loads((folder / "HKJC_Odds_History.json").read_text(encoding="utf-8"))
                if (history.get("platform") != "hkjc" or history.get("date") != day
                        or not _same_venue(history.get("venue"), venue)):
                    raise ValueError("賽日或者場地對唔上")
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                print(f"   ⚠️ {day} {venue} 賠率冇更新（{type(exc).__name__}: {exc}）")
                continue
            for race in races:
                try:
                    _refresh_race(race, folder, history, day, venue, now)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    print(f"   ⚠️ {day} {venue} R{race.get('race_number')} 賠率冇更新（{type(exc).__name__}: {exc}）")
