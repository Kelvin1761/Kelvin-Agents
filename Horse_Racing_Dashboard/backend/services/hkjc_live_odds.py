"""每次由已發佈快照出版時，重讀 HKJC 獨贏／位置價（淨係顯示，唔入評分）。

快照入面嘅價係重新評分嗰刻嘅價；即場重發只會用返快照，所以唔重讀就永遠停喺早段價。
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from services.hkjc_jackpot_display import HK, _instant, _same_venue
from services.parser_hkjc import prerace_odds


def _names(folder, number):
    logic = json.loads((folder / f"Race_{number}_Logic.json").read_text(encoding="utf-8"))
    return {int(n): str(h.get("horse_name") or "") for n, h in logic["horses"].items()}


def _refresh_race(race, folder, history):
    number, horses = race["race_number"], race["horses"]
    odds, at = prerace_odds(history, number)
    field = {h["horse_number"]: h for h in horses}
    # 賠率只有馬號：馬號要全部喺已發佈名單，而本機同號嘅馬亦要係同一匹，先可以貼價。
    names = _names(folder, number)
    if (not odds or not at or len(field) != len(horses) or not set(odds) <= set(field)
            or any(names.get(n) != field[n]["horse_name"] for n in odds)):
        return
    published = [h["market_odds_captured_at"] for h in horses if h.get("market_odds_captured_at")]
    if published and _instant(at) <= max(map(_instant, published)):
        return
    for n, horse in field.items():
        win, place = odds.get(n, (None, None))      # 新一輪已經冇價（例如退出）就唔留舊價
        horse["market_win_odds"], horse["market_place_odds"] = win, place
        horse["market_odds_captured_at"] = at if win or place else None


def refresh_odds(data, discover, *, now=None):
    """今日同之後嘅賽日先更新；身份對唔上或者檔案壞咗就留返快照嗰個價同時間。"""
    today = (now or datetime.now(timezone.utc)).astimezone(HK).date().isoformat()
    cards = [e for e in (data.get("races") or {}).values()
             if str((e.get("meeting") or {}).get("region") or "").lower() == "hkjc" and str(e["meeting"].get("date")) >= today]
    local = list(discover()) if cards else []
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
                    _refresh_race(race, folder, history)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    print(f"   ⚠️ {day} {venue} R{race.get('race_number')} 賠率冇更新（{type(exc).__name__}: {exc}）")
