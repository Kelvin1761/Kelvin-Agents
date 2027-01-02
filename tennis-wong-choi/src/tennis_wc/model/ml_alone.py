"""網球機器學習「單獨用」（EXP-20261227-02 A）做正式勝率：試上線・forward 監察中（Kelvin 2026-12-28 批）。

- 凍結模型（純數字樹 JSON）放資料根，repo 只放 `resources/ml_alone_manifest.json`（sha256、樹數、訓練截止日、輸入欄）。
  manifest 未填、未有「好過正式勝率」證據（vs_production 上界 < 0）、檔讀唔到、sha 對唔上 → 該場退返舊公式並寫明原因。
- 輸入 = `features.ml_inputs.table_row`（同訓練表同一份 code）；`features()` 係 Colab `alone_inputs()` 嘅純 Python 版，
  `freeze.py` 用成份訓練表逐位核對過先出模型。
- 預測 = (f(x) − f(−x))/2，f = 全部樹葉值相加（LightGBM raw score）；冇上下限，同 Colab 計 log-loss 一樣。
- 開關：環境變數 TENNIS_ML_ALONE，預設開；"0" = 成個退返舊公式。舊公式一直照計照記（`formula_probability`）。
- 只代表機率準咗，未證明贏莊家。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
from pathlib import Path

EXPERIMENT = "EXP-20261227-02"
SWITCH = "TENNIS_ML_ALONE"
FATIGUE_SWITCH = "TENNIS_ML_ALONE_FATIGUE"
MODEL_ENV = "TENNIS_ML_ALONE_MODEL"
LABEL = "網球機器學習勝率・試上線・forward 監察中"
TOOLTIP = ("正式勝率改用網球機器學習（單獨用，EXP-20261227-02 A）：歷史對校準 v2 每場 log-loss −0.01039 [−0.01255, −0.00822]。"
           "舊公式照計照記；3,000 場檢查，A 比舊公式差（95% CI 下界 >0）就撤回。女子賽（往績欠場地同發球數據）、缺輸入或模型讀唔到嘅場次用返舊公式。"
           "只代表機率準咗，未證明贏莊家。")
MANIFEST = Path(__file__).resolve().parent / "resources" / "ml_alone_manifest.json"
# 女子往績來源 2026-05-18 停更，之後往績冇場地同發球數據；同期 A 明顯差過舊公式（EXP-20270102-20）。
# 補返來源兼重新驗過先好拆。
WTA_STALE_SINCE = "2026-05-19"
CONTEXT = ("x_hv", "x_awt", "x_dist")

_CACHE: dict = {}


def enabled() -> bool:
    return os.environ.get(SWITCH, "1").strip() != "0"


def with_fatigue(conn, base, match, name, level, day, decision, start):
    """Collect I516 inputs alongside A. The frozen incumbent still reads its own columns."""
    if os.environ.get(FATIGUE_SWITCH, "").strip() != "1":
        return base
    from tennis_wc.model.features import cross_week_fatigue as fatigue
    try:
        fields = fatigue.forecast_fields(conn, match, name, level, day, decision, start)
    except (ValueError, TypeError, KeyError, sqlite3.DatabaseError) as exc:
        # An optional collection failure must be visible and preserve the incumbent prediction.
        fields = dict.fromkeys(fatigue.COLUMNS)
        fields["fatigue_error"] = f"{type(exc).__name__}: {exc}"
    return {**base, **fields, "fatigue_as_of": decision}


def _wta_stale(inputs) -> bool:
    return inputs.get("tour") == "WTA" and str(inputs.get("date") or "9999") >= WTA_STALE_SINCE


def prediction_allowed(pricing_json) -> bool:
    """撤回後（或者女子賽停用後）唔再用舊 A 預測做新價；已封存紀錄不變。
    過往賠率實力（EXP-20270102-17）撤回（開關閂／係數停用）之後，用咗混合嘅舊預測一樣唔准再用。"""
    on = active()
    try:
        payload = json.loads(pricing_json)
        model = payload["pricing"]["model"]
        if not (model.get("ml_alone") or {}).get("used", False):
            return True
        from tennis_wc.model import past_odds
        if (model.get("past_odds") or {}).get("used") and not past_odds.active():
            return False
        return on and not _wta_stale((payload.get("feature_snapshot") or {}).get("ml_alone_inputs") or {})
    except (TypeError, ValueError, KeyError, AttributeError):
        return on


def manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def model_path(man: dict) -> Path:
    override = os.environ.get(MODEL_ENV)
    if override:
        return Path(override).expanduser()
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or str(Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root).expanduser() / "models" / str(man["file"])


def _check(model: dict, man: dict) -> None:
    cols = model["columns"]
    if cols != man["columns"] or len(cols) != len(set(cols)):
        raise ValueError("輸入欄同 manifest 唔一樣")
    if int(model["rounds"]) != int(man["rounds"]) or len(model["trees"]) != int(model["rounds"]):
        raise ValueError("樹數同 manifest 唔一樣")
    if set(model["diff"]) != set(cols) or not set(model["filled"]) <= set(cols):
        raise ValueError("差值／補值欄唔齊")
    if [c for c in cols if not model["diff"][c]] != list(CONTEXT):
        raise ValueError("非差值欄應該只係賽事條件")
    unknown = [c for c in cols if c.startswith("m_") and c not in _DERIVED]
    if unknown:
        raise ValueError(f"唔識計嘅 m_ 欄：{unknown}")


def load() -> tuple[dict | None, str | None]:
    """(模型, None) 或 (None, 原因)。"""
    try:
        man = manifest()
    except (OSError, ValueError) as exc:
        return None, f"manifest 讀唔到：{exc}"
    if not isinstance(man, dict):
        return None, "manifest 格式唔啱"
    for key in ("vs_production", "parity", "checks", "frozen_age"):
        if man.get(key) is not None and not isinstance(man[key], dict):
            return None, "manifest 格式唔啱"
    if not isinstance((man.get("checks") or {}).get("walk_forward") or {}, dict) or not isinstance((man.get("vs_production") or {}).get("shrink_12pct") or {}, dict):
        return None, "manifest 格式唔啱"
    if not man.get("sha256"):
        return None, "未有凍結模型（manifest 未填 sha256）"
    hi = (man.get("vs_production") or {}).get("hi")
    if isinstance(hi, bool) or not isinstance(hi, (int, float)) or not hi < 0:
        return None, "未證明好過正式勝率（vs_production 95% CI 上界未 < 0）"
    # 三份證據必須同一張 Colab 結果；缺任何一份都唔啟用。
    fingerprint = man.get("colab_result_sha256")
    comparison = man.get("vs_production") or {}
    parity = man.get("parity") or {}
    wf = (man.get("checks") or {}).get("walk_forward") or {}
    predictions_sha = wf.get("predictions_sha256")
    sensitivity = comparison.get("shrink_12pct") or {}
    if (not _sha256(fingerprint)
            or comparison.get("colab_result_sha256") != fingerprint
            or parity.get("colab_result_sha256") != fingerprint
            or parity.get("model_sha256") != man["sha256"]
            or parity.get("ok") is not True or not isinstance(parity.get("rows"), int) or isinstance(parity.get("rows"), bool) or parity["rows"] < 300
            or wf.get("ok") is not True
            or wf.get("colab_result_sha256") != fingerprint
            or not _sha256(predictions_sha)
            or comparison.get("walk_forward_sha256") != predictions_sha
            or type(wf.get("max_day_sum_gap")) not in (int, float)
            or not 0 <= wf["max_day_sum_gap"] <= 1e-6
            or not isinstance(sensitivity.get("hi"), (int, float))
            or isinstance(sensitivity.get("hi"), bool) or not sensitivity["hi"] < 0):
        return None, "啟用證據未齊或指紋唔一致"
    age = man.get("frozen_age") or {}
    age_hi = age.get("hi")
    if (age.get("colab_result_sha256") != fingerprint or age.get("ok") is not True
            or type(age_hi) not in (int, float) or not -math.inf < age_hi < 0):
        return None, "凍結過期考驗證據未齊或未過閘"
    try:
        path = model_path(man)
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size, man["sha256"])
        if key in _CACHE:
            try:
                _check(_CACHE[key], man)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                return None, f"模型檔格式唔啱：{exc}"
            return _CACHE[key], None
        blob = path.read_bytes()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return None, f"模型檔讀唔到：{exc}"
    if hashlib.sha256(blob).hexdigest() != man["sha256"]:
        return None, "模型 sha256 對唔上"
    try:
        model = json.loads(blob)
        _check(model, man)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, f"模型檔格式唔啱：{exc}"
    model = {**model, "sha256": man["sha256"]}
    _CACHE.clear()
    _CACHE[key] = model
    return model, None


def _sha256(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def active() -> bool:
    """開關開住而且模型讀得到（標籤用）。"""
    return enabled() and load()[0] is not None


def _num(v) -> float:
    if v is None:
        return math.nan
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def _fill0(x: float) -> float:
    return 0. if math.isnan(x) else x


# prepare()（dimension_deep_tennis.py）用全部 +1 方向計嘅欄
_DERIVED = {
    "m_round": lambda r: _fill0(_num(r.get("z_round_edge"))),
    "m_form": lambda r: _fill0(_num(r.get("z_form_edge"))),
    "m_level": lambda r: _fill0(_num(r.get("z_level_edge"))),
    "m_rank": lambda r: _fill0(_num(r.get("z_rank_edge"))),
    "m_rating": lambda r: _fill0(_num(r.get("z_rating_surface")) - _num(r.get("z_rating_overall"))),
    "x_hv": lambda r: float(str(r.get("tier")) == "CHALLENGER"),
    "x_awt": lambda r: float(str(r.get("tour")) == "WTA"),
    "x_dist": lambda r: float(str(r.get("surface")) == "hard"),
}


def features(row: dict, model: dict) -> list[float]:
    """Colab `alone_inputs()` 嘅純 Python 版：m_ 欄同賽事條件照 prepare()；`filled` 欄缺就補 0，其餘缺就留空（NaN）。"""
    filled = set(model["filled"])
    out = []
    for c in model["columns"]:
        v = _DERIVED[c](row) if c in _DERIVED else _num(row.get(c))
        out.append(0. if c in filled and math.isnan(v) else v)
    return out


def _leaf(node: dict, x: list[float]) -> float:
    """一棵 LightGBM 樹（同 EXP-20261226-11 tree_value 一樣規則）。"""
    while "leaf_value" not in node:
        v, kind = x[node["split_feature"]], node["missing_type"]
        if math.isnan(v) and kind != "NaN":
            v = 0.
        if (kind == "NaN" and math.isnan(v)) or (kind == "Zero" and abs(v) <= 1e-35):
            left = node["default_left"]
        else:
            left = v <= node["threshold"]
        node = node["left_child" if left else "right_child"]
    return float(node["leaf_value"])


def raw_score(x: list[float], model: dict) -> float:
    total = 0.
    for tree in model["trees"]:
        total += _leaf(tree, x)
    return total


def score(x: list[float], model: dict) -> float:
    """(f(x) − f(−x))/2：差值欄反號、賽事條件唔變；主體掉轉剛好反號。"""
    mirror = [-v if model["diff"][c] else v for c, v in zip(model["columns"], x)]
    return (raw_score(x, model) - raw_score(mirror, model)) / 2


def apply(inputs) -> dict:
    """正式勝率用 A；任何一樣唔齊 → used=False 連原因（該場退返舊公式，唔填假值）。"""
    info: dict = {"experiment": EXPERIMENT, "used": False}
    model, why = load()
    if model is None:
        info["reason"] = why
        return info
    if not isinstance(inputs, dict):
        info["reason"] = "缺輸入：未砌輸入"
        return info
    if inputs.get("surface_source"):
        info["surface_source"] = inputs["surface_source"]
    if inputs.get("missing"):
        info["reason"] = f"缺輸入：{inputs['missing']}"
        return info
    from tennis_wc.model.features.ml_inputs import EDGE_COLUMNS
    required = {"date", "tour", "tier", "surface", *EDGE_COLUMNS} - {"z_rating_model"}
    if not required <= inputs.keys() or not str(inputs.get("surface") or "").strip() or any(
        not math.isfinite(_num(inputs.get(k))) for k in ("z_rating_overall", "z_rating_surface")
    ):
        info["reason"] = "缺輸入：必要欄未齊或 v2 評分無效"
        return info
    if inputs.get("tour") not in model["tours"] or inputs.get("tier") not in model["tiers"]:
        info["reason"] = f"巡迴賽／級別唔喺訓練範圍（{inputs.get('tour')}／{inputs.get('tier')}）"
        return info
    if _wta_stale(inputs):
        info["reason"] = "女子賽往績 2026 年 5 月起冇場地同發球數據，新模型未夠準，暫用舊公式"
        return info
    try:
        z = score(features(inputs, model), model)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        info["reason"] = f"計唔到：{type(exc).__name__}: {exc}"
        return info
    if not math.isfinite(z):
        info["reason"] = "計唔到：結果唔係有限數"
        return info
    info.update(used=True, logit=z, probability=1 / (1 + math.exp(-z)), model_sha256=model["sha256"], rounds=int(model["rounds"]))
    return info
