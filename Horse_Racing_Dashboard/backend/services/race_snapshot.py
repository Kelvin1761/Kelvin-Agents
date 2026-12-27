"""場次快照：同一次生成，每場只砌一個物件；精選、試驗頁同排名機率都由佢攞。

版本只認「實際讀到嘅原始分」（`shared_racing/scripts/score_identity.score_key`）：
- 賽卡：parser 砌場次嗰陣由自己讀到嘅逐匹原始分計 `race["score_version"]`；香港另記混合有冇套用。
  澳洲用原有模型分（混合收據套用之前），所以有冇開混合排名都對得返封存。
- 試驗資料：香港 feed 由當日評分檔、澳洲由封存，用同一條函數計 `score_key`。
兩邊一樣先當同一版；唔用顯示分、softmax、容差或者檔案摘要反推。對唔到一律當唔同版。

澳洲封存之後幾乎必定重評，所以唔同版唔等於冇數：`trial_mix` 用最新原有原始分＋封存試驗機率，
照封存同一條凍結公式重新合併；有正式混合收據就直接用收據嘅機率同名次。香港唔重計。

退出名單（澳洲 Odds.json）由 `generate_static` 每次生成讀一次，同一份交退款同呢度。
原始分只喺記憶體用，唔寫入頁面。
"""
from __future__ import annotations

import logging
import math
import re
import sys
from pathlib import Path

_SHARED = Path(__file__).resolve().parents[3] / ".agents/skills/shared_racing/scripts"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from score_identity import score_key  # noqa: E402

_AU_DAILY = _SHARED.parents[1] / "au_racing/au_daily_auto"
if str(_AU_DAILY) not in sys.path:
    sys.path.append(str(_AU_DAILY))

_HEX = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"\W+", re.UNICODE)
WIN_TOTAL_TOLERANCE = 0.02


def _name(value):
    return _NAME.sub("", str(value or "")).casefold()


def _venue(meeting):
    text = re.sub(r"^\d{4}-\d{2}-\d{2}[\s_]+", "", str(meeting or ""))
    return _name(re.sub(r"\s+Race\s+\d+-\d+$", "", text))


def _num(value):
    if isinstance(value, bool):
        raise ValueError("not a number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return value


def flagged_out(horse):
    return bool(horse.get("scratched") or horse.get("withdrawn") or horse.get("is_scratched"))


# ---------------------------------------------------------------- 版本摘要


def card_scores_version(horses, region, *, blend_applied=None):
    """parser 用：由賽卡自己讀到嘅原始分計版本。`horses` = [(馬號, 頁面分, 原始分)]。

    頁面分同原始分唔夾（一個檔係新、一個檔係舊）就唔出版本，精選同試驗頁當唔同版。
    """
    rows = list(horses)
    try:
        tolerance = 0.0501 if region == "au" else 0.0051       # 頁面分：澳洲一位小數，香港兩位
        if region == "au" and any(abs(float(shown) - float(raw)) > tolerance for _, shown, raw in rows):
            return None
        if region == "hkjc" and any(abs(float(shown[0]) - float(shown[1])) > tolerance for _, shown, _ in rows):
            return None
    except (TypeError, ValueError, IndexError):
        return None
    key = score_key({no: raw for no, _, raw in rows}) if len({r[0] for r in rows}) == len(rows) else None
    if key is None:
        return None
    return {"key": key, **({"blend_applied": blend_applied is True} if region == "hkjc" else {})}


def card_version(race):
    """賽卡記低嘅版本；冇或者格式唔啱就 None。"""
    version = race.get("score_version") if isinstance(race, dict) else None
    if not isinstance(version, dict) or not isinstance(version.get("key"), str) or not _HEX.fullmatch(version["key"]):
        return None
    return version


def score_source(race):
    """正式分來源：'blend' = 已合併試驗模型；'engine' = 原有模型；None = 證明唔到。"""
    if isinstance(race, dict) and race.get("model_blend"):
        return "blend"                      # 澳洲：有效混合收據（D11）
    version = card_version(race)
    if version is None:
        return None
    return "blend" if version.get("blend_applied") is True else "engine"


# ---------------------------------------------------------------- 一場


def covers_field(active):
    """正式獨贏率啱啱好覆蓋晒而家嘅出賽馬先用得；有馬退出但未重評就唔啱。"""
    try:
        probs = [h.get("model_probability") or {} for h in active]
        return bool(probs) and all(p.get("field_n") == len(active) for p in probs) \
            and abs(sum(_num(p.get("win")) for p in probs) - 1) <= WIN_TOTAL_TOLERANCE
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False


def _same_version(race, trial, region, late):
    version = card_version(race)
    if version is None or not isinstance(trial, dict) or trial.get("score_key") != version["key"]:
        return False
    if region == "hkjc":
        # 混合冇套用 = 正式分係原有模型，試驗資料（只列已混合場次）唔會係同一版
        return version.get("blend_applied") is True
    return late is not None


def _au_mix(race, active, trial, same):
    """澳洲一場嘅合併結果：({馬號: {win, rank, old}}, None) 或者 (None, 'added'／'unknown')；取消場次唔計。

    收據優先 → 同版照用封存數 → 重評過就重新合併。封存有而賽卡冇嘅馬當已退出；
    賽卡有而封存冇（後備補上）就冇試驗機率，成場唔出。
    """
    from blend_receipt import frozen
    from au_tabicl_features import logit_scalar, softmax

    feed = {str(h["no"]): h for h in trial["horses"]}
    cards = {str(h["horse_number"]): h for h in active}
    if len(feed) != len(trial["horses"]) or len(cards) != len(active) or len(cards) < 2:
        return None, "unknown"
    if cards.keys() - feed.keys():
        return None, "added"
    if any(not _name(h.get("horse_name")) or _name(h["horse_name"]) != _name(feed[no].get("name"))
           for no, h in cards.items()):
        return None, "unknown"
    if race.get("model_blend"):
        win = {no: _num((h.get("model_probability") or {}).get("win")) for no, h in cards.items()}
        rank_key = {no: _num(h["rank"]) for no, h in cards.items()}
        old_key = {no: _num(h["engine_rank"]) for no, h in cards.items()}
    else:
        if same:
            win = {no: _num(feed[no]["mix_p"]) for no in cards}
            old_key = {no: -_num(feed[no]["engine_p"]) for no in cards}
        else:
            if card_version(race) is None:
                return None, "unknown"
            raw = {no: _num((h.get("score_overlays") or {}).get("ability_score")) for no, h in cards.items()}
            params = frozen()
            win = dict(zip(cards, softmax([params["a"] * raw[no] / 10 + params["b"] * logit_scalar(_num(feed[no]["p_win_sealed"]))
                                           for no in cards])))
            old_key = {no: -v for no, v in raw.items()}
        rank_key = {no: -v for no, v in win.items()}
    # 收據仲覆蓋晒而家成場就用返賽卡嗰個數，唔再除一次總和，免得兩頁差 0.1%
    total = 1.0 if race.get("model_blend") and covers_field(active) else sum(win.values())
    if total <= 0 or min(win.values()) < 0:
        return None, "unknown"

    def ranks(key):
        return {no: i for i, no in enumerate(sorted(key, key=lambda n: (key[n], int(n))), 1)}
    rank, old = ranks(rank_key), ranks(old_key)
    return {no: {"win": win[no] / total, "rank": rank[no], "old": old[no]} for no in cards}, None


def build_race(race, trial, region, late):
    """一場嘅快照。`late` = 呢場臨場退出馬號；None = 讀唔到退出名單。

    回傳 dict：horses（賽卡全部）、active（剔走退出）、late（仍喺賽卡而臨場退出嘅馬號；None = 唔知）、
    trial（同版或者重新合併到先有嘅試驗馬匹）、mix（澳洲合併結果）、mix_note（點解冇合併結果）、same_version、covers（正式機率覆蓋晒而家出賽馬）、source。
    """
    horses = race.get("horses") or []
    if not isinstance(horses, list):
        raise TypeError("horses")
    present = [str(h.get("horse_number")) for h in horses if isinstance(h, dict) and not flagged_out(h)]
    relevant = None if late is None else sorted({str(n) for n in late} & set(present), key=lambda n: (len(n), n))
    active = [h for h in horses if isinstance(h, dict) and not flagged_out(h)
              and str(h.get("horse_number")) not in (relevant or ())]
    same = _same_version(race, trial, region, late)
    # 分數相同亦要核對完整馬號及馬名；同號換馬唔可以顯示舊機率。
    if same:
        feed = trial.get("horses")
        try:
            card_names = {str(h["horse_number"]): _name(h["horse_name"]) for h in horses}
            feed_names = {str(h["no"]): _name(h["name"]) for h in feed}
            same = (len(card_names) == len(horses) == len(feed_names) == len(feed)
                    and bool(card_names) and all(card_names.values()) and card_names == feed_names)
        except (TypeError, KeyError, AttributeError):
            same = False
    mix, mix_note = None, None
    if region == "au" and race.get("abandoned"):
        mix_note = "abandoned"
    elif region == "au" and late is not None and isinstance(trial, dict) and isinstance(trial.get("horses"), list):
        try:
            mix, mix_note = _au_mix(race, active, trial, same)
        except (ArithmeticError, AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            # 只係冇合併數字；退出馬核實同撤票照做
            logging.getLogger(__name__).warning("合併勝率計唔到（%s）", type(exc).__name__)
            mix_note = "unknown"
    return {
        "region": region,
        "horses": horses,
        "active": active,
        "late": relevant,
        "trial": trial if same or mix else None,
        "mix": mix,
        "mix_note": mix_note,
        "has_trial": isinstance(trial, dict) and isinstance(trial.get("horses"), list),
        "same_version": same,
        "covers": late is not None and (region != "hkjc" or card_version(race) is not None) and covers_field(active),
        "source": score_source(race),
    }


# ---------------------------------------------------------------- 一次生成


def index_feed(feed):
    """{(日期, 馬場, 場次): 試驗場次}；壞咗嘅場次當冇資料。"""
    out = {}
    meetings = feed.get("meetings") if isinstance(feed, dict) else None
    for meeting in meetings if isinstance(meetings, list) else []:
        if not isinstance(meeting, dict) or not isinstance(meeting.get("races"), list):
            continue
        key = (str(meeting.get("date")), _venue(meeting.get("meeting")))
        for race in meeting["races"]:
            if not isinstance(race, dict) or not isinstance(race.get("horses"), list):
                continue
            out[(*key, str(race.get("race")))] = race
    return out


def races(data, *, hk_trial=None, au_trial=None, scratched=()):
    """逐場出 (race, region, label, trial, late)；快照由 `build_race` 喺 caller 嘅 try 入面砌。

    `scratched`：{(日期, 馬場, 場次): {馬號}}；None = 退出名單讀唔到（澳洲唔判）。香港唔靠呢張名單。
    """
    late = {(str(d), _name(v), str(n)): sorted(nums) for (d, v, n), nums in dict(scratched or {}).items()}
    feeds = {"hkjc": index_feed(hk_trial), "au": index_feed(au_trial)}
    for meeting in data.get("meetings") or []:
        region = "hkjc" if str(meeting.get("region", "")).lower() == "hkjc" else "au"
        day, venue = str(meeting.get("date")), meeting.get("venue")
        groups = ((data.get("races") or {}).get(f"{day}|{venue}") or {}).get("races_by_analyst")
        for rows in groups.values() if isinstance(groups, dict) else ():
            for race in rows if isinstance(rows, list) else ():
                if not isinstance(race, dict):
                    continue
                key = (day, _name(venue), str(race.get("race_number")))
                out = [] if region == "hkjc" else None if scratched is None else late.get(key) if isinstance(scratched, dict) else []
                yield race, region, f"{day} {venue} R{race.get('race_number')}", feeds[region].get(key), out
