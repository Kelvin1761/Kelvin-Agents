"""測試用：寫一個「官方格式」賽日 —— 每場賽果自帶日期／場地／場號，再配排位表，
等統一入口 `hkjc_verified_results` 驗證得過。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hkjc_verified_results import folder_request  # noqa: E402


def write_card(meeting, number, horses):
    """horses = {馬號: 馬名}"""
    meeting = Path(meeting)
    body = "".join(f"馬號: {n}\n馬名: {name}\n\n" for n, name in horses.items())
    (meeting / f"{meeting.name[5:10]} Race {number} 排位表.md").write_text(
        f"場次: 第{number}場\n\n{body}", encoding="utf-8")


def official_meeting(meeting, races, *, day=None, venue=None, name="全日賽果.json", cards=None):
    """races = {場號: [賽果列]}；1 至最大場號之間冇列嘅場次，補一場三匹馬嘅正常賽果。
    排位表預設由賽果有馬號嘅列生成；`cards` 可以逐場指定。"""
    meeting = Path(meeting)
    meeting.mkdir(parents=True, exist_ok=True)
    folder_day, folder_venue = folder_request(meeting)
    day, venue = day or folder_day, venue or folder_venue
    races = {int(k): v for k, v in races.items()}
    payload = {}
    for n in range(1, max(races) + 1):
        rows = races.get(n) or [{"pos": str(i), "horse_no": str(i), "horse_name": f"R{n}馬{i}"} for i in (1, 2, 3)]
        payload[str(n)] = {"racedate": day, "venue": venue, "race_no": n, "results": rows}
        card = (cards or {}).get(n) or {str(r["horse_no"]).strip(): r["horse_name"]
                                        for r in rows if str(r.get("horse_no") or "").strip()}
        write_card(meeting, n, card)
    path = meeting / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path
