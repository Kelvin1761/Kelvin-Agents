"""新模型（TabICL）混合試上線（EXP-20261222-38；Kelvin 2026-12-22 批）。

    u     = a·raw/10 + b·logit(p)
    delta = 10·u/β0 − raw，再減全場均值（場內零和）

raw = 加混合之前嘅最終原始分，扣走試閘加減（試閘唔入混合，足額另加）；p = 新模型賽前估嘅前三名機率，由 hkjc_model_blend_live.py 寫入場次 `Model_Blend.json`。
只有排程設咗 WC_HKJC_MODEL_BLEND=1 先會用（回放、golden、shadow arm 永遠係純引擎）。
成場先用：出賽馬唔齊或多咗、換騎師／檔位／負磅、過期、壞檔 → 成場 0，照現有模型，`python_auto_model_blend` 寫明原因。
`ENABLED = False` = 即刻撤回，標籤一齊消失。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path

ENABLED = True
FILE_NAME = "Model_Blend.json"
ENV = "WC_HKJC_MODEL_BLEND"
FROZEN_PATH = Path(__file__).resolve().parents[2] / "resources" / "hkjc_model_blend.json"
DELTA_KEY = "model_blend_delta"
P_KEY = "model_blend_p"
STATUS_KEY = "python_auto_model_blend"
# 混合公式版本：次序（引擎分扣試閘 → 混合 → 全場置中 → 試閘足額加）或者算式一改就要加。
PROTOCOL = "blend1"
# 2026-12-23 上線起、未有寫低版本嗰批封存 Logic 用嘅公式＋凍結參數。寫死，唔跟住之後嘅參數檔變。
FIRST_VERSION = "blend1:3fb47619d651"


def frozen() -> dict:
    return json.loads(FROZEN_PATH.read_text(encoding="utf-8"))


def version(params=None) -> str:
    """混合公式＋凍結參數；唔包每日預測檔，所以同一個模型每日都係同一個版本。"""
    params = {k: float(v) for k, v in (frozen() if params is None else params).items() if k != "fit"}
    return f"{PROTOCOL}:{hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]}"


def blended_model_id(base: str) -> str:
    """而家上線緊嗰個混合模型嘅有效 ID。"""
    return f"{base}+{version()}"


def effective_model_id(logic_data: dict) -> str:
    """呢場真正出分嘅模型：純引擎／退回 = 基礎版本；混合 = 基礎版本＋混合版本。

    只讀推導，舊封存檔照讀唔回寫。旗標、逐匹混合痕跡同基礎版本有任何矛盾 → ValueError，成場唔用。
    """
    autos = [a for h in (logic_data.get("horses") or {}).values()
             if isinstance(h, dict) and isinstance(a := h.get("python_auto"), dict) and a.get("ability_score_raw") is not None]
    bases = {a.get("scoring_contract_id") for a in autos}
    base = next(iter(bases)) if len(bases) == 1 else None
    if not isinstance(base, str) or not base:
        raise ValueError("同場基礎版本缺少或者唔一致")
    traces = {(DELTA_KEY in a, P_KEY in a) for a in autos}
    status = logic_data.get(STATUS_KEY)
    applied = status.get("applied") if isinstance(status, dict) else (False if status is None else None)
    if type(applied) is not bool or traces != {(applied, applied)}:
        raise ValueError("混合旗標同逐匹記錄唔一致")
    if not applied:
        return base
    try:
        valid = all(math.isfinite(float(a[DELTA_KEY])) and 0.0 <= float(a[P_KEY]) <= 1.0 for a in autos)
    except (TypeError, ValueError):
        valid = False
    used = status.get("version", FIRST_VERSION)
    if not valid or not isinstance(used, str) or not used:
        raise ValueError("混合記錄無效")
    return f"{base}+{used}"


def seal(races: dict) -> str:
    """預測內容本身嘅封印：檔壞咗或者被改過就唔用。"""
    return hashlib.sha256(json.dumps(races, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fingerprint(horse: dict) -> list[str]:
    """封印時同評分時一定要一樣；任何一項唔同 = 預測過期。"""
    values = [horse.get("hkjc_horse_id"), horse.get("jockey"), horse.get("barrier"), horse.get("weight")]
    if any(v in (None, "") for v in values):
        raise ValueError("排位資料未齊")
    return [str(v).strip() for v in values]


def deltas(raw: dict, prob: dict, params: dict) -> dict:
    """{馬號: 原始分}、{馬號: p} → {馬號: 場內零和加減分}。"""
    lo = float(params["clip"])
    out = {}
    for k, r in raw.items():
        p = float(prob[k])
        if not (math.isfinite(p) and 0.0 <= p <= 1.0 and math.isfinite(r)):
            raise ValueError("新模型機率無效")
        p = min(max(p, lo), 1.0 - lo)
        out[k] = 10.0 * (params["a"] * r / 10.0 + params["b"] * math.log(p / (1.0 - p))) / params["beta0"] - r
    mean = sum(out.values()) / len(out)
    return {k: v - mean for k, v in out.items()}


def engine_share() -> float:
    """引擎分差每 1 分，混合後同場兩匹馬嘅最終原始分差剩幾多（a/β0；單匹絕對值仲有全場置中）。"""
    params = frozen()
    return float(params["a"]) / float(params["beta0"])


def _load(meeting_dir: Path, race_context: dict, scored: dict) -> dict:
    path = Path(meeting_dir) / FILE_NAME
    if not path.is_file():
        raise ValueError("新模型預測未有")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("date") != str(race_context.get("race_date") or "")[:10]:
        raise ValueError("新模型預測唔係今個賽日")
    if data.get("seal") != seal(data.get("races")):
        raise ValueError("新模型預測檔內容唔完整")
    race = (data.get("races") or {}).get(str(race_context.get("race_number") or ""))
    if not race:
        raise ValueError("新模型冇今場預測")
    if dt.datetime.fromisoformat(data["generated_at"]) >= dt.datetime.fromisoformat(race["start_utc"]):
        raise ValueError("新模型預測唔係賽前")
    sealed = race["horses"]
    if set(sealed) != {str(k) for k in scored}:   # 退出／後備會改變場內相對特徵
        raise ValueError("出賽馬有變，新模型預測過期")
    for k, h in scored.items():
        if sealed[str(k)]["fingerprint"] != fingerprint(h):
            raise ValueError(f"{k} 號馬排位有改動，新模型預測過期")
    return {k: sealed[str(k)]["p"] for k in scored}


def clear(horses: dict) -> None:
    for h in horses.values():
        auto = h.get("python_auto") if isinstance(h, dict) else None
        if isinstance(auto, dict):
            auto.pop(DELTA_KEY, None)
            auto.pop(P_KEY, None)


def apply(logic_data: dict, race_context: dict, meeting_dir) -> dict | None:
    """所有後置調整之後、評分構成同排名之前。冇開 = 完全唔郁任何輸出。"""
    logic_data.pop(STATUS_KEY, None)
    horses = logic_data.get("horses") or {}
    if not ENABLED or os.environ.get(ENV) != "1":
        return None
    clear(horses)
    try:
        if any(isinstance(h, dict) and not (isinstance(h.get("python_auto"), dict) and h["python_auto"].get("ability_score_raw") is not None)
               for h in horses.values()):
            raise ValueError("有馬未有引擎分")
        scored = {k: h for k, h in horses.items() if isinstance(h, dict)}
        if len(scored) < 2:
            raise ValueError("出賽馬少過兩匹")
        prob = _load(Path(meeting_dir), race_context, scored)
        # 試閘（EXP-20261223-10）喺混合之後先足額計：新模型睇唔到試閘，放入去會被混合縮到約 15%（四季回放：足額好過縮細）。
        params = frozen()
        add = deltas({k: float(h["python_auto"]["ability_score_raw"]) - float(h["python_auto"].get("trial_score_delta") or 0.0)
                      for k, h in scored.items()}, prob, params)
        blend_version = version(params)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        reason = str(exc) if type(exc) is ValueError else "新模型預測檔讀唔到"
        status = {"applied": False, "reason": reason}
        logic_data[STATUS_KEY] = status
        return status
    from .scoring import compute_grade, to_display_scale
    for k, h in scored.items():
        auto, d = h["python_auto"], round(add[k], 4)
        for target in (auto, *((auto.get("shadow_profiles") or {}).values())):
            try:
                raw = round(float(target.get("ability_score_raw")) + d, 4)
            except (TypeError, ValueError):
                continue
            target["ability_score_raw"] = raw
            target["ability_score"] = round(to_display_scale(raw), 2)
            target["grade"] = compute_grade(target["ability_score"])
            if target is not auto:   # shadow 係同一匹馬嘅反事實：後置加減兩邊一樣
                target["ability_delta"] = round(target["ability_score"] - auto["ability_score"], 2)
                target.setdefault("sip_flags", []).append({"reason": "model_blend", "boost": d, "boost_scale": "raw"})
        auto[DELTA_KEY] = d
        auto[P_KEY] = round(float(prob[k]), 6)
    status = {"applied": True, "reason": "", "version": blend_version}
    logic_data[STATUS_KEY] = status
    return status
