"""新模型（TabICL）混合試上線（D11，Kelvin 2026-12-25 批；證據 EXP-20261224-61，權重凍結喺 EXP-20261222-43）。

    u     = w_a·ability/10 + w_b·logit(p_win)
    delta = 10·u/engine_weight − ability，再減全場均值（場內零和）

ability = 加混合之前嘅綜合戰力分（已包 Lpos）；p_win = 新模型賽前估嘅頭馬機率，由 au_model_blend_live.py 寫入場次 `Model_Blend.json`。
只有排程設咗 WC_AU_MODEL_BLEND=1 先會用（回放、golden、shadow arm 永遠係純引擎）。
成場先用：預測過期、壞檔、出賽馬名單／騎練檔磅／引擎分有變 → 成場 0，照現有模型，`python_auto_model_blend` 寫明原因。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path

FILE_NAME = "Model_Blend.json"
ENV = "WC_AU_MODEL_BLEND"
FROZEN_PATH = Path(__file__).resolve().parents[3] / "au_daily_auto" / "resources" / "au_tabicl_frozen.json"
DELTA_KEY = "model_blend_delta"
PROB_KEY = "model_blend_p"
STATUS_KEY = "python_auto_model_blend"
CLIP = 1e-4
RAW_TOLERANCE = 3e-4
LABEL = "新模型（試上線・forward 監察中）"


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def frozen() -> dict:
    """只讀凍結權重，唔重新擬合。"""
    data = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    (a, b), weight = data["blend_weights"], data["engine_weight"]
    if data.get("frozen") is not True or not all(math.isfinite(x) for x in (a, b, weight)) or weight <= 0:
        raise ValueError("新模型凍結權重無效")
    return {"a": float(a), "b": float(b), "engine_weight": float(weight)}


def seal(document: dict) -> str:
    """成份預測檔（除咗封印本身）嘅 sha256：檔壞咗或者被改過就唔用。"""
    body = {k: v for k, v in document.items() if k != "seal"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def fingerprint(horse: dict) -> list[str]:
    """攞預測時同評分時一定要一樣；任何一項唔同 = 預測過期。"""
    values = [horse.get(k) for k in ("horse_name", "jockey", "trainer", "barrier", "weight")]
    if any(v is None or not str(v).strip() for v in values):
        raise ValueError("排位資料未齊")
    return [str(v).strip() for v in values]


def deltas(ability: dict, prob: dict, params: dict) -> dict:
    """{馬號: 引擎分}、{馬號: p_win} → {馬號: 場內零和加減分}。"""
    out = {}
    for k, score in ability.items():
        p = float(prob[k])
        if not (math.isfinite(p) and 0.0 <= p <= 1.0 and math.isfinite(score)):
            raise ValueError("新模型機率或者引擎分無效")
        p = min(max(p, CLIP), 1.0 - CLIP)
        u = params["a"] * score / 10.0 + params["b"] * math.log(p / (1.0 - p))
        out[k] = 10.0 * u / params["engine_weight"] - score
    mean = sum(out.values()) / len(out)
    return {k: v - mean for k, v in out.items()}


def _utc(text) -> dt.datetime:
    value = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("新模型預測檔時間冇時區")
    return value


def _load(meeting_dir: Path, race_no: str, scored: dict, scored_at: dt.datetime) -> dict:
    path = meeting_dir / FILE_NAME
    if path.is_symlink() or not path.is_file():
        raise ValueError("新模型預測未有")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or data.get("meeting") != meeting_dir.name or data.get("date") != meeting_dir.name[:10]:
        raise ValueError("新模型預測唔係今個場次")
    if data.get("seal") != seal(data):
        raise ValueError("新模型預測檔內容唔完整")
    race = (data.get("races") or {}).get(race_no)
    if not race:
        raise ValueError("新模型冇今場預測")
    if not _utc(data["generated_at"]) <= scored_at < _utc(race["start_utc"]):
        raise ValueError("新模型預測或者今次評分唔係賽前")
    sealed = race["horses"]
    if set(sealed) != set(scored):   # 退出／後備會改變場內相對特徵
        raise ValueError("出賽馬有變，新模型預測過期")
    for k, horse in scored.items():
        if sealed[k]["fingerprint"] != fingerprint(horse):
            raise ValueError(f"{k} 號馬排位有改動，新模型預測過期")
        # 引擎分係新模型嘅輸入：場地或者 Lpos 令佢變咗，舊預測就唔可以再用。
        if not abs(float(sealed[k]["engine_score"]) - float(horse["python_auto"]["ability_score"])) <= RAW_TOLERANCE:
            raise ValueError(f"{k} 號馬引擎分已變，新模型預測過期")
    return {k: sealed[k]["p"] for k in scored}


def plan(logic_data: dict, meeting_dir, race_no, scored_at: dt.datetime) -> dict:
    """→ {馬號: (delta, p)}；用唔到 = {}，原因寫入 `python_auto_model_blend`。冇開 = 清走舊狀態就算，唔郁其他。"""
    logic_data.pop(STATUS_KEY, None)
    if not enabled():
        return {}
    try:
        scored = {str(k): h for k, h in (logic_data.get("horses") or {}).items()
                  if isinstance(h, dict) and not h.get("scratched")}
        if len(scored) < 2:
            raise ValueError("出賽馬少過兩匹")
        if any((h.get("python_auto") or {}).get("ability_score") is None for h in scored.values()):
            raise ValueError("有馬未有引擎分")
        prob = _load(Path(meeting_dir), str(race_no), scored, scored_at)
        add = deltas({k: float(h["python_auto"]["ability_score"]) for k, h in scored.items()}, prob, frozen())
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        logic_data[STATUS_KEY] = {"applied": False, "reason": str(exc) if type(exc) is ValueError else "新模型預測檔讀唔到"}
        return {}
    logic_data[STATUS_KEY] = {"applied": True, "reason": ""}
    return {k: (round(d, 4), round(float(prob[k]), 6)) for k, d in add.items()}


def tag(auto: dict) -> tuple[str, dict] | None:
    """(good/bad/note, chip)；冇用混合就冇 chip。"""
    if DELTA_KEY not in auto:
        return None
    d = float(auto[DELTA_KEY])
    tone = "note" if abs(d) < 0.5 else "good" if d > 0 else "bad"
    return tone, {
        "label": f"新模型 {d:+.1f} 分・試上線",
        "why": f"{LABEL}：新模型賽前估頭馬機率 {float(auto[PROB_KEY]):.1%}，同引擎分合併後呢匹加減 {d:+.2f} 分"
               "（全場加埋係零）。歷史 1,600 場首選贏多 1.69 個百分點，未贏到市場；儲夠 1,000 場判一次留唔留。",
        "scored": True, "impact": d,
    }
