"""本日精選三關（K173／K176，EXP-20261224-60）。純顯示：唔改入分、排名、落注或者紙上帳。

三關只喺呢度計，頁面淨係讀每場 `featured_pick`：
1. 首選拋離第二名 >=3 分。香港用未合併新模型嘅原始分（研究用嗰把尺）；澳洲正式分同封存時嗰版分都要夠。
2. 原有模型同試驗模型都揀佢第一。
3. 合併勝率係第二高嗰匹嘅 1.5 倍或以上。
退出馬唔計（澳洲連賠率快照見到嘅最新退出）。試驗資料未出就係 waiting，唔會退返得分差嘅舊門檻。
開跑後唔再判：只保留開跑前判過（`judged_at` 早過開跑時間）嗰個結果，冇就唔寫。
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

_SKILLS = Path(__file__).resolve().parents[3] / ".agents/skills"
_SHARED = _SKILLS / "shared_racing/scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

WIN_RATIO = 1.5
WIN_TOTAL_TOLERANCE = 0.02
_NAME = re.compile(r"\W+", re.UNICODE)


def _name(value):
    return _NAME.sub("", str(value or "")).casefold()


def _venue(meeting):
    text = re.sub(r"^\d{4}-\d{2}-\d{2}[\s_]+", "", str(meeting or ""))
    return _name(re.sub(r"\s+Race\s+\d+-\d+$", "", text))


def _active(horse, scratched=()):
    return str(horse.get("horse_number")) not in scratched and not (horse.get("scratched") or horse.get("withdrawn") or horse.get("is_scratched"))


def covers_field(active):
    """正式獨贏率啱啱好覆蓋晒而家嘅出賽馬先用得；有馬退出但未重評就唔啱。精選同試驗頁共用。"""
    probs = [h.get("model_probability") or {} for h in active]
    try:
        return bool(probs) and all(p.get("field_n") == len(active) for p in probs) \
            and abs(sum(_num(p.get("win")) for p in probs) - 1) <= WIN_TOTAL_TOLERANCE
    except (TypeError, ValueError, OverflowError):
        return False


def _num(value):
    if isinstance(value, bool):
        raise ValueError("not a number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return value


@lru_cache(maxsize=1)
def _au_engine_weight():
    """封存勝率 = softmax(權重 x 分 / 10)；權重只讀凍結檔，唔另寫一份。"""
    frozen = json.loads((_SKILLS / "au_racing/au_daily_auto/resources/au_tabicl_frozen.json").read_text(encoding="utf-8"))
    return _num(frozen["engine_weight"])


def _index(feed):
    """壞咗嘅場次當冇資料（waiting），唔會拖冧成個 build。"""
    out = {}
    meetings = feed.get("meetings") if isinstance(feed, dict) else None
    for meeting in meetings if isinstance(meetings, list) else []:
        if not isinstance(meeting, dict) or not isinstance(meeting.get("races"), list):
            continue
        key = (str(meeting.get("date")), _venue(meeting.get("meeting")))
        for race in meeting["races"]:
            if not isinstance(race, dict) or not isinstance(race.get("horses"), list):
                continue
            out[(*key, str(race.get("race")))] = race["horses"]
    return out


def _best(rows, key):
    """唯一最高嗰匹；同分就冇首選。"""
    top = max(r[key] for r in rows)
    first = [r for r in rows if r[key] == top]
    return first[0]["no"] if len(first) == 1 else None


def judge(horses, trial, region, scratched=()):
    """一場嘅三關結果。`trial` 係試驗模型嗰場嘅馬匹；資料夾唔啱就拋錯。"""
    from leader_gap import classify_gap

    active = [h for h in horses if _active(h, scratched)]
    by_no = {str(h["no"]): h for h in trial}
    if len(by_no) != len(trial) or len({str(h["horse_number"]) for h in active}) != len(active) or len(active) < 2:
        raise ValueError("field not unique")
    if region == "hkjc" and not covers_field(active):
        raise ValueError("probabilities cover another field")
    rows, sealed = [], {}
    for horse in active:
        no = str(horse["horse_number"])
        other = by_no.get(no)
        if other is None or _name(other.get("name")) != _name(horse.get("horse_name")) or not _name(horse.get("horse_name")):
            raise ValueError("runner changed")
        if region == "hkjc":
            # 頁面顯示緊嘅獨贏率已經係合併後，用返同一個數，唔會同一匹馬兩個勝率。
            score, single, win = other["current_raw"], other["p"], horse["model_probability"]["win"]
        else:
            score, single, win = horse["ability_score"], other["p_win"], other["mix_p"]
            sealed[no] = _num(other["engine_p"])
        rows.append({"no": no, "score": _num(score), "trial": _num(single), "win": _num(win)})
    total = sum(r["win"] for r in rows)
    if region == "au":
        # 封存包埋之後退出嘅馬；剔走後重新夾返 100%。
        if total <= 0:
            raise ValueError("no probability")
        for r in rows:
            r["win"] /= total
    order = sorted(rows, key=lambda r: -r["score"])
    first, second = order[:2]
    gap = classify_gap(first["score"], second["score"], region)
    clear = gap["category"] == "clear"
    if sealed:
        one, two = sorted(sealed.values(), reverse=True)[:2]
        if two <= 0:
            raise ValueError("no sealed probability")
        if sealed[first["no"]] != one:
            # 封存之後重評過而換咗首選：合併勝率仲係舊分數計，唔可以夾埋判。
            raise ValueError("official leader changed after sealing")
        # 合併勝率用封存嗰版分計，所以嗰版都要拋離 3 分，唔可以淨係重評後先夠。
        clear = clear and classify_gap(10 * math.log(one / two) / _au_engine_weight(), 0, region)["category"] == "clear"
    rival = max(r["win"] for r in rows if r is not first)
    if rival <= 0:
        raise ValueError("no rival probability")
    checks = {
        "gap": clear,
        "both": _best(rows, "score") == first["no"] == _best(rows, "trial"),
        "ratio": first["win"] >= WIN_RATIO * rival - 1e-9,
    }
    return {
        "status": "pass" if all(checks.values()) else "no",
        "leader": int(first["no"]),
        "gap": gap["gap"],
        "ratio": round(first["win"] / rival, 2),
        "win": round(first["win"], 4),
        "failed": [k for k, ok in checks.items() if not ok],
    }


def _started(race, now):
    start = race.get("start_time")
    return type(start) in (int, float) and start <= now


def _kept(old, race):
    """開跑前判過先留；冇時間證明就唔留。"""
    stamp = old.get("judged_at") if isinstance(old, dict) else None
    return type(stamp) in (int, float) and stamp < race["start_time"] and old.get("status") in ("pass", "no")


def attach(data, *, hk_trial=None, au_trial=None, scratched=None, now=None):
    """每場寫入 `featured_pick`；讀唔到試驗資料就 waiting，馬匹對唔上就 changed。"""
    now = time.time() if now is None else now
    late = {(str(d), _name(v), str(n)): sorted(nums) for (d, v, n), nums in (scratched or {}).items()}
    feeds = {"hkjc": _index(hk_trial), "au": _index(au_trial)}
    for meeting in data.get("meetings") or []:
        region = "hkjc" if str(meeting.get("region", "")).lower() == "hkjc" else "au"
        day, venue = str(meeting.get("date")), meeting.get("venue")
        races = (data.get("races") or {}).get(f"{day}|{venue}") or {}
        groups = races.get("races_by_analyst")
        for rows in groups.values() if isinstance(groups, dict) else ():
            for race in rows if isinstance(rows, list) else ():
                if not isinstance(race, dict):
                    continue
                old = race.pop("featured_pick", None)
                race.pop("late_scratched", None)
                race.pop("win_covers_field", None)
                out = late.get((day, _name(venue), str(race.get("race_number"))), []) if region == "au" else []
                if out:
                    race["late_scratched"] = out
                if region == "hkjc" and covers_field([h for h in race.get("horses") or [] if _active(h)]):
                    race["win_covers_field"] = True
                if race.get("abandoned"):
                    continue
                if _started(race, now):
                    if _kept(old, race):
                        race["featured_pick"] = old
                    continue
                trial = feeds[region].get((day, _name(venue), str(race.get("race_number"))))
                if not trial:
                    race["featured_pick"] = {"status": "waiting"}
                    continue
                try:
                    race["featured_pick"] = {**judge(race.get("horses") or [], trial, region, out), "judged_at": int(now)}
                except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    race["featured_pick"] = {"status": "changed"}
