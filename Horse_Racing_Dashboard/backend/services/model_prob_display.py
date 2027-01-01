"""Dashboard 機率（shadow · 未入分）：每匹馬「入頭三／獨贏」機會（Kelvin 2026-11-26「做 1-3」第 2 項）。

一樣嘢只准一個標準：機率**只**由 `shared_racing/scripts/model_probability.py` 計（同 AU log-loss 判決尺同一條公式；
參數 `<資料根>/AU_Prob_Calibration.json` 每晚 walk-forward 重 fit）。呢度唔重寫公式，只係調用 `top3_probs`／`win_probs`。
舊 Monte Carlo（`mc_simulator.py`）2026-05 之後已冇輸出，dashboard 只喺舊場次標「舊版模擬」顯示。

顯示條件（任何一個唔符合 = 唔顯示，唔扮有）：
  * 參數 `status == "ok"`（現行模型夠 20 個賽日先 fit）；
  * 參數 `model_id` == 而家嘅 `model_probability.model_id(platform)`（模型改咗而參數未重 fit = 唔顯示）；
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


def calibration_path(platform, data_root=None):
    model = _mp()
    root = Path(data_root) if data_root else model.default_root(platform)
    return root / model.OUTPUT_NAMES[platform]


@lru_cache(maxsize=4)
def _read_document(path, mtime_ns, size, inode):
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc if isinstance(doc, dict) else None


def load_document(platform: str, data_root: Optional[str] = None) -> Optional[dict]:
    """成份校準檔（唔理純引擎 status）；讀唔到 = None。混合嗰格（`blend`）由呢度攞。"""
    try:
        path = calibration_path(platform, data_root)
        stat = path.stat()
        return _read_document(path, stat.st_mtime_ns, stat.st_size, stat.st_ino)
    except Exception:  # noqa: BLE001 — 顯示層：讀唔到就唔顯示，唔可以令 deploy 死
        return None


def load_params(platform: str, data_root: Optional[str] = None) -> Optional[dict]:
    """→ 可以用嘅純引擎參數，或者 None。"""
    try:
        M = _mp()
        params = load_document(platform, data_root)
        if not params or params.get("status") != "ok" or params.get("model_id") != M.model_id(platform):
            return None
        if not _valid_fit(params, M, win=True):
            return None
        return params
    except Exception:  # noqa: BLE001 — 顯示層：讀唔到就唔顯示，唔可以令 deploy 死
        return None


def _valid_fit(params, model, *, win=False):
    fields = ("a", "alpha", "gamma", "beta_win") if win else ("a", "alpha", "gamma")
    return (isinstance(params, dict) and params.get("status") == "ok"
            and type(params.get("n_days")) is int and params["n_days"] >= model.WARMUP_DAYS
            and all(type(params.get(k)) in (int, float) and math.isfinite(params[k]) for k in fields))


def _abilities(rows, expected=None) -> dict[int, float]:
    """{馬號: 分}；`expected`（頁面已解析嘅馬）唔夾就 {}。"""
    out: dict[int, float] = {}
    for row in rows:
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


def _official(csv_path: Path, platform: str):
    """呢場有冇有效混合收據（`blend_receipt.official`）；冇 / HKJC = None。"""
    import re
    m = re.fullmatch(r"Race_(\d+)_Auto_Scoring\.csv", Path(csv_path).name)
    if platform != "au" or not m:
        return None
    _mp()                                        # 放好共用 scripts 路徑
    import blend_receipt
    folder = Path(csv_path).parent
    return blend_receipt.official(folder, int(m.group(1))) if blend_receipt.has_receipts(folder) else None


def _pure_ok(params, race_date) -> bool:
    try:
        return bool(params) and date.fromisoformat(params.get("fit_until") or "") < date.fromisoformat(race_date or "")
    except (TypeError, ValueError):
        return False


def race_probabilities(csv_path: Path, platform: str = "au", data_root: Optional[str] = None, race_date: Optional[str] = None, *, expected=None) -> dict[int, dict]:
    """→ {馬號: {top3, win, fit_until, n_days, model_id}}；唔符合條件 = {}。

    先由 `official()` 決定有冇混合：有 = 混合嗰路（唔經純引擎參數 status）；純引擎參數缺失只令
    `engine_win`／`engine_place` 變 unavailable。冇收據 = 原有純引擎路，結果同以前一樣。"""
    if not Path(csv_path).exists():
        return {}
    try:
        official = _official(csv_path, platform)
    except Exception:  # noqa: BLE001 — 顯示層：收據讀唔到 = 照純引擎
        official = None
    params = load_params(platform, data_root)
    if official is None and not _pure_ok(params, race_date):
        return {}
    try:
        with Path(csv_path).open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if official is not None:
            import blend_receipt
            try:
                published = blend_receipt.overlay(rows, official)
            except ValueError:
                official, published = None, rows       # CSV 同收據唔夾 = 照純引擎
                if not _pure_ok(params, race_date):
                    return {}
        else:
            published = rows
        ab = _abilities(published, expected=expected)
    except (ValueError, OSError, TypeError, csv.Error, OverflowError):
        return {}
    if expected is not None and set(ab) != set(expected):
        return {}
    if len(ab) < 2:
        return {}
    nums = sorted(ab)
    if official is None:
        return calibrated(nums, [ab[n] for n in nums], params, platform, race_date)
    # 混合排名：已發佈分用混合自己嗰套校準，「原有」用純引擎嗰套，兩套唔會撈埋。
    out = _blend_probabilities(nums, [ab[n] for n in nums], load_document(platform, data_root) or {}, platform, race_date)
    engine = _abilities(rows)
    pure = (calibrated(nums, [engine[n] for n in nums], params, platform, race_date)
            if _pure_ok(params, race_date) and set(engine) == set(ab) else {})
    for n, p in out.items():
        # 計唔到「原有」就寫明唔可用；頁面唔准攞混合機率頂上
        p.update(engine_status="ok" if pure else "unavailable",
                 engine_win=pure[n]["win"] if pure else None, engine_place=pure[n]["place"] if pure else None)
    return out


def _blend_probabilities(nums, raws, params, platform, race_date):
    """有得用嘅混合校準就用；未夠賽日 = 獨贏用凍結公式，頭三同入位留空（冇校準唔估）。"""
    M = _mp()
    try:
        blend = params.get("blend") or {}
        if blend.get("model_id") == M.blend_model_id():
            out = _calibrated(nums, raws, blend, platform, race_date, expected_id=blend["model_id"])
            if out:
                return out
        from au_racing_engine.market_reference import places_paid
        win = [float(v) for v in M.blend_win_probs(raws)]
        if not all(math.isfinite(v) and 0 <= v <= 1 for v in win):
            return {}
        return {n: {"top3": None, "win": _published(w), "place": None, "places_paid": places_paid(len(nums)),
                    "basis": "frozen_weights", "fit_until": None, "n_days": blend.get("n_days") or 0,
                    "n_races": blend.get("n_races") or 0, "model_id": M.blend_model_id(), "field_n": len(nums),
                    "experiment": "EXP-20261224-61"} for n, w in zip(nums, win)}
    except (OSError, KeyError, TypeError, AttributeError, ValueError, ArithmeticError, ImportError):
        return {}


def _published(value):
    value = float(value)
    rounded = round(value, 4)
    # The joint distribution needs a strictly positive mass. Do not
    # manufacture a zero or a guaranteed winner at the rounding boundary.
    return value if rounded in (0, 1) else rounded


def calibrated(nums, raws, params, platform, race_date):
    """No market fallback. Two paid places require a distinct prior fit."""
    try:
        return _calibrated(nums, raws, params, platform, race_date)
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError, ImportError):
        return {}


def _calibrated(nums, raws, params, platform, race_date, expected_id=None):
    M = _mp()
    if (platform not in ("au", "hkjc") or not _valid_fit(params, M, win=True)
            or params.get("model_id") != (expected_id or M.model_id(platform))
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
    return {n: {"top3": _published(t), "win": _published(w),
                "place": _published(p) if p is not None and p >= w else None,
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
