"""本日精選三關（K173／K176，EXP-20261224-60）。純顯示：唔改入分、排名、落注或者紙上帳。

三關只喺呢度計，頁面淨係讀每場 `featured_pick`：
1. 首選拋離第二名：澳洲用頁面顯示分 >=3 分。香港用未合併新模型嘅**原始分** >=3.0（`HK_RAW_GAP`，
   嚴格比較；歷史回放係先四捨五入到一位小數先比，所以只係近似），寫出街換算做頁面嗰把顯示尺，約 6.8 分。
2. 原有模型同試驗模型都揀佢第一。
3. 合併勝率係第二高嗰匹嘅 1.5 倍或以上。

版本核對只喺 `race_snapshot`：賽卡同試驗資料嘅逐匹原始分一樣（香港仲要混合有套用）先判，
否則 changed。退出馬唔計（澳洲連賠率快照見到嘅最新退出）。試驗資料未出就係 waiting。
香港有馬退出而未重評就係 scratched。
開跑後唔再判：只保留開跑前判過（`judged_at` 早過開跑時間）嗰個結果，連埋判嗰陣嘅顯示數字；冇就唔寫。
冇開跑時間就證明唔到係賽前，所以唔判，亦唔郁舊紀錄。
"""
from __future__ import annotations

import copy
import math
import sys
import time
from decimal import Decimal
from pathlib import Path

from .race_snapshot import _name, _num, build_race, card_version, covers_field, flagged_out, races

_SKILLS = Path(__file__).resolve().parents[3] / ".agents/skills"
_SHARED = _SKILLS / "shared_racing/scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

WIN_RATIO = 1.5
HK_RAW_GAP = 3.0        # 原始分，唔係頁面嗰把顯示尺
_JUDGE_ERRORS = (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError)

__all__ = ["HK_RAW_GAP", "WIN_RATIO", "attach", "awaiting_rescore", "clear_unverified", "covers_field", "judge"]


def awaiting_rescore(horses):
    """有馬退出，但機率仲係舊名單計。"""
    active = [h for h in horses if not flagged_out(h)]
    sizes = {(h.get("model_probability") or {}).get("field_n") for h in active}
    return len(sizes) == 1 and type(size := sizes.pop()) is int and size > len(active) > 0


def _hk_display():
    path = str(_SKILLS / "hkjc_racing/hkjc_wong_choi_auto/scripts")
    if path not in sys.path:
        sys.path.insert(0, path)
    from hkjc_racing_engine import scoring
    return scoring


def _best(rows, key):
    """唯一最高嗰匹；同分就冇首選。"""
    top = max(r[key] for r in rows)
    first = [r for r in rows if r[key] == top]
    return first[0]["no"] if len(first) == 1 else None


def _own(horse, blended=False):
    """判嗰陣正式模型嘅獨贏／入位，連同結果一齊保存；開跑後唔再讀新賽卡。"""
    prob = horse.get("model_probability") or {}
    if blended:
        if prob.get("engine_status") != "ok":
            return None
        return {k: v for k, v in {"win": prob.get("engine_win"), "place": prob.get("engine_place"),
                                   "places_paid": prob.get("places_paid")}.items() if v is not None} or None
    keep = {k: prob[k] for k in ("win", "place", "places_paid") if k in prob}
    return keep or None


def judge(snap):
    """一場嘅三關結果；`snap` 係 `race_snapshot.build_race` 嘅同版快照。資料唔啱就拋錯。"""
    from leader_gap import classify_gap

    region, trial, active = snap["region"], snap["trial"], snap["active"]
    if not snap["same_version"] or trial is None:
        raise ValueError("card and trial come from different scoring runs")
    feed = trial["horses"]
    by_no = {str(h["no"]): h for h in feed}
    if len(by_no) != len(feed) or len({str(h["horse_number"]) for h in active}) != len(active) or len(active) < 2:
        raise ValueError("field not unique")
    if region == "hkjc" and not snap["covers"]:
        raise ValueError("probabilities cover another field")
    if region == "au":
        cards = {str(h["horse_number"]) for h in snap["horses"]}
        if len(cards) != len(snap["horses"]) or cards != by_no.keys():
            raise ValueError("card and trial fields differ")
    rows = []
    for horse in active:
        no = str(horse["horse_number"])
        other = by_no.get(no)
        if other is None or not _name(horse.get("horse_name")) or _name(other.get("name")) != _name(horse.get("horse_name")):
            raise ValueError("runner changed")
        if region == "hkjc":
            # 頁面顯示緊嘅獨贏率已經係合併後，用返同一個數，唔會同一匹馬兩個勝率。
            row = {"score": other["current_raw"], "tie": 0, "trial": other["p"], "win": horse["model_probability"]["win"]}
        else:
            # 同一版先到呢度：封存原有勝率同原始分同一次序，用嚟分顯示同分
            # 開咗混合排名嘅賽卡，第一關照用原有模型分（同歷史回放、香港口徑一致）
            own = horse.get("engine_ability_score")
            row = {"score": horse["ability_score"] if own is None else own, "tie": other["engine_p"],
                   "trial": other["p_win"], "win": other["mix_p"]}
        rows.append({"no": no, "horse": horse, **{k: _num(v) for k, v in row.items()}})
    if region == "au":
        # 封存包埋之後退出嘅馬；剔走後重新夾返 100%。
        total = sum(r["win"] for r in rows)
        if total <= 0:
            raise ValueError("no probability")
        for r in rows:
            r["win"] /= total
    # 同分就跟同一版嘅次序，再唔得跟馬號：結果唔可以睇馬匹排列次序
    order = sorted(rows, key=lambda r: (-r["score"], -r["tie"], int(r["no"])))
    first, second = order[:2]
    if region == "hkjc":
        clear = Decimal(str(first["score"])) - Decimal(str(second["score"])) >= Decimal(str(HK_RAW_GAP))
        gap = round((first["score"] - second["score"]) * _hk_display().DISPLAY_SLOPE, 1)
    else:
        one = classify_gap(first["score"], second["score"], region)
        clear, gap = one["category"] == "clear", one["gap"]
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
        "leader_name": first["horse"]["horse_name"],
        "gap": gap,
        "ratio": round(first["win"] / rival, 2),
        "win": round(first["win"], 4),
        "own": _own(first["horse"], region == "au" and snap["source"] == "blend") if snap["covers"] else None,
        "source": snap["source"],
        "failed": [k for k, ok in checks.items() if not ok],
    }


def _start(race):
    start = race.get("start_time")
    return start if type(start) in (int, float) and math.isfinite(start) and start > 0 else None


def _kept(old, start, horses):
    """開跑前判過先留；冇時間證明就唔留。"""
    stamp = old.get("judged_at") if isinstance(old, dict) else None
    return (type(stamp) in (int, float) and stamp < start and old.get("status") in ("pass", "no")
            and bool(_name(old.get("leader_name")))
            and len([h for h in horses if str(h.get("horse_number")) == str(old.get("leader"))
                     and _name(h.get("horse_name")) == _name(old.get("leader_name"))]) == 1)


_DERIVED = ("featured_pick", "late_scratched", "win_covers_field", "trial_same_version")


def _withdraw_ticket(race, region, out, late, now):
    """以賽前最後核實嘅名單同當刻票上馬號判斷。"""
    if region != "au":
        return
    ticket, start = race.get("ticket_preview"), _start(race)
    if start is not None and now < start and out is not None:
        race["verified_scratchings"] = sorted({str(n) for n in out})
    verified = out if start is not None and now < start else race.get("verified_scratchings")
    if not isinstance(ticket, dict) or not ticket.get("pools"):
        return
    if start is None:
        race["ticket_preview"] = {"unavailable": True, "notice": "scratch_unknown"}
        return
    if verified is None:
        race["ticket_preview"] = {"unavailable": True, "notice": "scratch_unknown"}
        return
    numbers = {str(n) for pool in ticket["pools"].values() if isinstance(pool, dict)
               for row in pool.get("rows", []) if isinstance(row, dict)
               for n in row.get("numbers", [])}
    if numbers.intersection(map(str, verified)):
        race["ticket_preview"] = {"unavailable": True, "notice": "scratched"}


def _attach_race(race, trial, region, out, now):
    """寫一場。`out` = 臨場退出馬號；None = 讀唔到退出名單，所以唔可以判。"""
    old = race.get("featured_pick")
    for key in _DERIVED:
        race.pop(key, None)
    snap = build_race(race, trial, region, out)
    horses = snap["horses"]
    _withdraw_ticket(race, region, out, snap["late"], now)
    if snap["late"]:
        race["late_scratched"] = snap["late"]
    if snap["covers"]:
        race["win_covers_field"] = True
    if snap["same_version"]:
        race["trial_same_version"] = True
    if race.get("abandoned"):
        return
    start = _start(race)
    if start is None:
        if old is not None:
            race["featured_pick"] = old
        return
    if start <= now:
        if _kept(old, start, horses):
            race["featured_pick"] = old
        return
    if region == "hkjc" and (awaiting_rescore(horses) or (any(flagged_out(h) for h in horses) and not any(h.get("model_probability") for h in horses))):
        race["featured_pick"] = {"status": "scratched"}
    elif region == "hkjc" and snap["source"] == "engine":
        race["featured_pick"] = {"status": "changed"}
    elif not snap["has_trial"]:
        race["featured_pick"] = {"status": "waiting"}
    elif out is None or not snap["same_version"]:
        race["featured_pick"] = {"status": "changed"}
    else:
        try:
            race["featured_pick"] = {**judge(snap), "judged_at": int(now)}
            pick = race["featured_pick"]
            pick["display_horse"] = copy.deepcopy(next(h for h in horses if str(h.get("horse_number")) == str(pick["leader"])))
            pick["display_race"] = {"start_time": start, "watch": copy.deepcopy(race.get("watch"))}
        except _JUDGE_ERRORS:
            race["featured_pick"] = {"status": "changed"}


def attach(data, *, hk_trial=None, au_trial=None, scratched=(), now=None):
    """每場寫入 `featured_pick`、`late_scratched`、`win_covers_field`、`trial_same_version`。

    `scratched=None` = 退出名單讀唔到，澳洲唔判。回傳資料壞咗、要出聲嘅場次。
    """
    now = time.time() if now is None else now
    broken = []
    for race, region, label, trial, out in races(data, hk_trial=hk_trial, au_trial=au_trial, scratched=scratched):
        try:
            _attach_race(race, trial, region, out, now)
        except Exception as exc:  # noqa: BLE001 — 一場壞資料唔可以整冧成個發佈
            for key in _DERIVED:
                race.pop(key, None)
            race["featured_pick"] = {"status": "changed"}
            broken.append(f"{label}（{type(exc).__name__}）")
    return broken


def clear_unverified(data, now=None):
    """成個精選計唔到：唔可以沿用上次發佈嘅結果，連試驗頁標記一齊清走；只留開跑前判過嘅紀錄。"""
    now = time.time() if now is None else now
    for race, region, _label, _trial, _out in races(data):
        _withdraw_ticket(race, region, None, None, now)
        old = race.get("featured_pick")
        for key in _DERIVED:
            race.pop(key, None)
        start = _start(race)
        try:
            keep = (start is None and old is not None) or (start is not None and start <= now and _kept(old, start, race.get("horses") or []))
        except (AttributeError, TypeError):
            keep = False
        if keep:
            race["featured_pick"] = old     # 冇開跑時間嘅舊紀錄照留（頁面唔會列冇時間嘅場次）
