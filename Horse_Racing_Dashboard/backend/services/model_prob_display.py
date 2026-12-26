"""Dashboard 機率（shadow · 未入分）：每匹馬「入頭三／獨贏」機會（Kelvin 2026-11-26「做 1-3」第 2 項）。

一樣嘢只准一個標準：機率**只**由 `shared_racing/scripts/model_probability.py` 計（同 AU log-loss 判決尺同一條公式；
參數 `<資料根>/AU_Prob_Calibration.json` 每晚 walk-forward 重 fit）。呢度唔重寫公式，只係調用 `top3_probs`／`win_probs`。
舊 Monte Carlo（`mc_simulator.py`）2026-05 之後已冇輸出，dashboard 只喺舊場次標「舊版模擬」顯示。

顯示條件（任何一個唔符合 = 唔顯示，唔扮有）：
  * 參數 `status == "ok"`（現行模型夠 20 個賽日先 fit）；
  * 參數 `model_id` == 而家嘅模型（`model_probability.known_model_ids`；模型改咗而參數未重 fit = 唔顯示）；
    HKJC 純引擎同混合模型各有一套，逐場用返出分嗰個模型嗰套，混合未夠 20 個賽日就寫明樣本不足；
  * 嗰場 `Race_N_Auto_Scoring.csv` 讀到每匹馬嘅 `ability_score`（N = 發佈時評分嘅馬數）。
HKJC 用 ticket_display 驗賽前快照，再用 Logic 嘅 `ability_score_raw` 同同一套校準。

純顯示：唔改任何分數、排名、grade。
"""
from __future__ import annotations

import csv
import json
import math
import sys
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[3]
SHARED = REPO / ".agents" / "skills" / "shared_racing" / "scripts"


def _mp():
    if str(SHARED) not in sys.path:
        sys.path.insert(0, str(SHARED))
    import model_probability as M  # noqa: E402
    return M


@lru_cache(maxsize=4)
def load_params(platform: str, data_root: Optional[str] = None, model_id: Optional[str] = None) -> Optional[dict]:
    """→ 可以用嘅參數，或者 None。HKJC 混合模型要傳 `model_id`，只攞佢自己嗰套，唔會借純引擎。"""
    try:
        M = _mp()
        root = Path(data_root) if data_root else M.default_root(platform)
        params = json.loads((root / M.OUTPUT_NAMES[platform]).read_text(encoding="utf-8"))
        if platform == "hkjc" and not M.is_split_calibration(params):
            return None  # 分開純引擎／混合之前嘅舊檔：兩個模型混埋 fit，等重 fit
        wanted = model_id or M.model_id(platform)
        if platform == "hkjc" and wanted != params.get("model_id"):
            params = params["blended"]
        if platform == "hkjc" and not M.is_split_calibration(params):
            return None
        if params.get("status") != "ok" or params.get("model_id") != wanted or wanted not in M.known_model_ids(platform):
            return None
        if not _valid_fit(params, M, win=True):
            return None
        return params
    except Exception:  # noqa: BLE001 — 顯示層：讀唔到就唔顯示，唔可以令 deploy 死
        return None


def stale_hkjc_probability(prob) -> bool:
    """已發佈嘅香港機率仲可唔可以留：舊模型，或者分拆之前兩個模型混埋 fit 嘅，都唔得。讀唔到定義當唔得。"""
    try:
        M = _mp()
        return not M.is_split_calibration(prob) or prob.get("model_id") not in M.known_model_ids("hkjc")
    except Exception:  # noqa: BLE001
        return True


def calibration_days(model_id: str, data_root: Optional[str] = None) -> Optional[int]:
    """HKJC 呢個有效模型而家有幾多個校準賽日；讀唔到或者唔係同一個模型 = None。"""
    try:
        M = _mp()
        root = Path(data_root) if data_root else M.default_root("hkjc")
        params = json.loads((root / M.OUTPUT_NAMES["hkjc"]).read_text(encoding="utf-8"))
        row = next(r for r in (params, params["blended"]) if r["model_id"] == model_id)
        return row["n_days"] if type(row["n_days"]) is int else None
    except Exception:  # noqa: BLE001 — 只係提示文字
        return None


def _valid_fit(params, model, *, win=False):
    fields = ("a", "alpha", "gamma", "beta_win") if win else ("a", "alpha", "gamma")
    return (isinstance(params, dict) and params.get("status") == "ok"
            and type(params.get("n_days")) is int and params["n_days"] >= model.WARMUP_DAYS
            and all(type(params.get(k)) in (int, float) and math.isfinite(params[k]) for k in fields))


def _abilities(csv_path: Path, expected=None) -> dict[int, float]:
    out: dict[int, float] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                number = float(row["horse_number"])
                score = float(row["ability_score"])
                if not number.is_integer() or number <= 0 or int(number) in out or not math.isfinite(score):
                    return {}
                if expected is not None:
                    horse = expected.get(int(number))
                    if not horse or str(horse["horse_name"]).casefold().strip() != row["horse_name"].casefold().strip():
                        return {}
                    if (abs(float(horse["ability_score"]) - score) > .050001
                            or int(horse["rank"]) != int(row["rank"])):
                        return {}
                out[int(number)] = score
            except (TypeError, ValueError, KeyError):
                return {}
    return out


def race_probabilities(csv_path: Path, platform: str = "au", data_root: Optional[str] = None, race_date: Optional[str] = None, *, expected=None) -> dict[int, dict]:
    """→ {馬號: {top3, win, fit_until, n_days, model_id}}；唔符合條件 = {}。"""
    params = load_params(platform, data_root)
    if not params or not Path(csv_path).exists():
        return {}
    try:
        if date.fromisoformat(params.get("fit_until") or "") >= date.fromisoformat(race_date or ""):
            return {}
    except (TypeError, ValueError):
        return {}
    try:
        ab = _abilities(Path(csv_path), expected=expected)
    except (ValueError, OSError, TypeError, csv.Error, OverflowError):
        return {}
    if expected is not None and set(ab) != set(expected):
        return {}
    if len(ab) < 2:
        return {}
    nums = sorted(ab)
    raws = [ab[n] for n in nums]
    return calibrated(nums, raws, params, platform, race_date)


def calibrated(nums, raws, params, platform, race_date):
    """No market fallback. Two paid places require a distinct prior fit."""
    try:
        return _calibrated(nums, raws, params, platform, race_date)
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError, ImportError):
        return {}


def _calibrated(nums, raws, params, platform, race_date):
    M = _mp()
    if (platform not in ("au", "hkjc") or not _valid_fit(params, M, win=True)
            or params.get("model_id") not in M.known_model_ids(platform)
            or any(type(v) is not int or v <= 0 for v in nums)
            or any(isinstance(v, bool) for v in raws)):
        return {}
    if (len(nums) != len(raws) or len(set(nums)) != len(nums) or len(nums) < 2
            or not all(math.isfinite(float(s)) for s in raws)
            or date.fromisoformat(params["fit_until"]) >= date.fromisoformat(race_date)):
        return {}
    if platform == "au":
        from au_racing_engine.market_reference import places_paid
        paid = places_paid(len(nums))
    elif platform == "hkjc":
        daily = str(REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto")
        if daily not in sys.path:
            sys.path.insert(0, daily)
        from hkjc_benter_place import places
        paid = places(len(nums)) if len(nums) >= 4 else 0
    else:
        return {}
    top3 = M.top3_probs(raws, params, platform)
    win = M.win_probs(raws, params["beta_win"])
    meta = {"fit_until": params.get("fit_until"), "n_days": params.get("n_days"), "n_races": params.get("n_races"),
            "model_id": params.get("model_id"), "field_n": len(nums), "experiment": "EXP-20261125-07"}
    if platform == "hkjc":
        meta["calibration"] = params.get("calibration")
    if not all(math.isfinite(v) and 0 <= v <= 1 for seq in (win, top3) for v in seq):
        return {}
    top2 = params.get("top2") or {}
    place = [None] * len(nums)
    # The published marginals use the same projection as the joint-ticket
    # calculation. A broken or unready top-two fit need not hide a valid WIN.
    try:
        from exotic_probability import project_top2, project_top3
        if paid == 3:
            place = project_top3(top3, win)
        elif (paid == 2 and _valid_fit(top2, M)
              and date.fromisoformat(top2["fit_until"]) <= date.fromisoformat(params["fit_until"])):
            raw = M.top2_probs(raws, top2)
            if all(math.isfinite(v) for v in raw):
                place = project_top2(raw, win)
                meta["place_fit_until"] = top2["fit_until"]
    except (ImportError, KeyError, ValueError, TypeError, ArithmeticError):
        pass
    if not all(0 <= p <= 1 for seq in (win, top3, place) for p in seq if p is not None):
        return {}
    def published(value):
        value = float(value)
        rounded = round(value, 4)
        # The joint distribution needs a strictly positive mass. Do not
        # manufacture a zero or a guaranteed winner at the rounding boundary.
        return value if rounded in (0, 1) else rounded

    return {n: {"top3": published(t), "win": published(w),
                "place": published(p) if p is not None and p >= w else None,
                "places_paid": paid, **meta}
            for n, t, w, p in zip(nums, top3, win, place)}


def attach(horses, csv_path: Path, platform: str = "au", data_root: Optional[str] = None, race_date: Optional[str] = None) -> int:
    """將機率掛落 `horse.model_probability`（純顯示）。→ 掛咗幾多匹。"""
    try:
        numbers = [int(h.horse_number) for h in horses]
        if not all(getattr(h, "horse_name", None) and getattr(h, "rank", None) for h in horses):
            return 0
        expected = {int(h.horse_number): {"horse_name": h.horse_name, "rank": h.rank,
                                         "ability_score": h.ability_score} for h in horses}
        probs = race_probabilities(csv_path, platform, data_root, race_date, expected=expected)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 0
    if len(probs) != len(numbers) or set(probs) != set(numbers):
        return 0
    count = 0
    for h in horses:
        p = probs.get(int(h.horse_number)) if probs else None
        if p:
            h.model_probability = p
            count += 1
    return count
