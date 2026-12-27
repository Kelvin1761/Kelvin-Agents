"""EXP-20261226-01：讀輸入、擋 12 月、擋未來資料、12 月一次性開封紀錄。唔會改任何生產檔。"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


def exploratory(out):
    """移除正式判決；統計數字保留供探索。"""
    out.pop("chosen", None)
    for candidate in out.get("candidates", {}).values():
        candidate.pop("passes", None)
        candidate.pop("reading", None)
    out["verdict"] = "探索統計：設定不符登記，唔作正式判決"
    return out

NBA = Path(__file__).resolve().parents[4] / ".agents/skills/nba"
sys.path.insert(0, str(NBA))
from nba_engine import model  # noqa: E402  只讀：用嚟核對 p_ms4 係咪現行正式公式

STATS = model.STATS
DEC, JAN = "2026-12-01", "2027-01-01"
HOLDOUT = {"2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03"}   # 舊留底日，任何模式都唔准入
KEY = ("date", "game", "player", "stat", "line")
PROBS = ("p_s4", "p_ms4", "p_new")
TIMES = ("decision_at", "inputs_asof", "tip_at", "settled_at")
LEGS = KEY + ("team", "price") + PROBS + TIMES + ("outcome", "exclude_reason")
SGM_EXTRA = ("in_strict", "in_fallback", "minutes_pred", "minutes_actual")
QUOTES = ("date", "game", "legs", "quoted_at", "tip_at", "status", "sgm_price")
SYDNEY = ZoneInfo("Australia/Sydney")


class InputError(ValueError):
    """輸入唔合格：成個 run 停，唔會靜靜雞掉行。"""


class DecemberLocked(InputError):
    """2026-12 未開封（或者已經開過）。"""


def stamp(text, name):
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        value = None
    if value is None or value.tzinfo is None:
        raise InputError(f"{name} 要係帶時區嘅 ISO 時間")
    return value


def _gate(day, tip, window, path):
    """只睇日期同開賽時間；其他欄位喺呢步過咗之前唔會解讀。"""
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise ValueError
        date.fromisoformat(day)
    except ValueError:
        raise InputError(f"{path}：date 要係 YYYY-MM-DD") from None
    local = stamp(tip, "tip_at").astimezone(SYDNEY).date().isoformat()
    if window == "dev" and max(day, local) >= DEC:
        raise DecemberLocked(f"{path}：入面有 2026-12-01 或之後嘅資料，預設拒絕讀取")
    if window == "dev" and day < "2026-10-21":
        raise InputError(f"{path}：開發資料早過登記開始日")
    if local != day:
        raise InputError(f"{path}：date 同開賽時間嘅悉尼日期唔夾")
    if day in HOLDOUT:
        raise InputError(f"{path}：入面有舊留底日")
    if window == "confirm" and not DEC <= day < JAN:
        raise InputError(f"{path}：確認檔只准有 2026-12")


def header(path, required, columns=None):
    with open(path, newline="", encoding="utf-8") as handle:
        names = next(csv.reader(handle), [])
    where = {c: (columns or {}).get(c, c) for c in required}
    missing = [f"{c}（{n}）" for c, n in where.items() if n not in names]
    if missing or len(set(names)) != len(names):
        raise InputError(f"{path}：缺欄或者欄名重複：{missing}")
    return {c: names.index(n) for c, n in where.items()}, len(names)


def read_csv(path, required, window="dev", columns=None):
    if window not in ("dev", "confirm"):
        raise ValueError(window)
    where, width = header(path, required, columns)
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle, strict=True)
        next(reader)
        for raw in reader:
            if len(raw) != width:
                raise InputError(f"{path}：第 {reader.line_num} 行欄數唔啱")
            _gate(raw[where["date"]], raw[where["tip_at"]], window, path)
            rows.append({c: raw[i].strip() for c, i in where.items()})
    if not rows:
        raise InputError(f"{path}：冇資料")
    return rows


def load_legs(paths, *, sgm=False, columns=None, tolerance=1e-3):
    """[(檔案, 模式)] -> (逐欄 numpy 陣列, 計數)。任何缺值、重複、時間次序錯都會停。"""
    if not math.isfinite(tolerance) or not 0 <= tolerance <= 1e-3:
        raise InputError("公式容差必須介乎 0 同 0.001")
    required = LEGS + (SGM_EXTRA if sgm else ())
    raw = [r for path, window in paths for r in read_csv(path, required, window, columns)]
    seen, kept, excluded, bad = set(), [], {}, {}

    def problem(name):
        bad[name] = bad.get(name, 0) + 1

    for r in raw:
        if r["exclude_reason"]:           # 賽前已知原因，由砌檔程式寫明；逐個原因報數
            excluded[r["exclude_reason"]] = excluded.get(r["exclude_reason"], 0) + 1
            continue
        blank = [c for c in required if c != "exclude_reason" and r[c] == ""]
        for c in blank:
            problem(f"缺 {c}")
        if blank:
            continue
        try:
            out = dict(r, **{c: float(r[c]) for c in ("line", "price") + PROBS})
            if sgm:
                out["minutes_pred"] = float(r["minutes_pred"])
                out["minutes_actual"] = float(r["minutes_actual"] or "nan")
        except ValueError:
            problem("數字欄壞咗")
            continue
        times = {c: stamp(r[c], c) for c in TIMES}
        start = datetime.combine(date.fromisoformat(r["date"]) - timedelta(days=1), time(21), tzinfo=SYDNEY)
        if not start <= times["decision_at"] < start + timedelta(hours=1):
            problem("決定時間唔喺前一晚 21:00 時段")
        if not times["inputs_asof"] <= times["decision_at"] < times["tip_at"] < times["settled_at"]:
            problem("時間次序錯（要 inputs_asof ≤ decision_at < tip_at < settled_at）")
        if r["stat"] not in STATS or r["outcome"] not in ("hit", "miss", "void"):
            problem("stat／outcome 唔認得")
            continue
        if not (out["line"] >= 1 and out["line"].is_integer() and math.isfinite(out["price"]) and out["price"] > 1
                and all(0 < out[c] < 1 for c in PROBS)):
            problem("線、賠率或者機率超出範圍")
            continue
        official = model.ms2_prob(r["stat"], out["price"], out["p_s4"])
        if abs(official - out["p_ms4"]) > tolerance:
            problem("p_ms4 同現行正式公式對唔上")
        if sgm:
            if r["in_strict"] not in ("0", "1") or r["in_fallback"] not in ("0", "1"):
                problem("in_strict／in_fallback 要係 0 或 1")
            if (not math.isfinite(out["minutes_pred"]) or not out["minutes_pred"] > 0
                    or not math.isfinite(out["minutes_actual"])
                    or (out["minutes_actual"] != 0 if r["outcome"] == "void" else not out["minutes_actual"] > 0)):
                problem("上陣時間要大過 0")
            out.update({c: r[c] == "1" for c in ("in_strict", "in_fallback")})
        key = tuple(out[c] for c in KEY)
        if key in seen:
            problem("重複行")
        seen.add(key)
        out.update({c: t.timestamp() for c, t in times.items()})
        kept.append(out)
    if bad:
        raise InputError("輸入唔合格，成個 run 停：" + "；".join(f"{k} {v} 行" for k, v in sorted(bad.items())))
    if not kept:
        raise InputError("冇可用行")
    kept.sort(key=lambda r: tuple(r[c] for c in KEY))
    data = {c: np.array([r[c] for r in kept]) for c in required if c != "exclude_reason"}
    data["y"] = np.where(data["outcome"] == "hit", 1.0, 0.0)
    return data, {"讀入": len(raw), "可用": len(kept), "作廢（冇上陣）": int((data["outcome"] == "void").sum()),
                  "賽前剔走": dict(sorted(excluded.items()))}


def take(data, mask):
    return {c: v[mask] for c, v in data.items()}


def usable_before(data, day):
    """目標日可以用嚟擬合嘅行：日期嚴格早過、結果喺嗰日最早一次決定之前已經有。"""
    decision = data["decision_at"][data["date"] == day].min()
    return (data["date"] < day) & (data["settled_at"] < decision)


def boot(day, num, den=None, *, family=1, draws=10000, seed=20261225):
    """按日成對 bootstrap（ratio of sums）。family > 1 另報 Bonferroni 兩邊界。"""
    names, inv = np.unique(day, return_inverse=True)
    n = np.bincount(inv, num)
    k = np.bincount(inv, np.ones(len(num)) if den is None else den)
    i = np.random.default_rng(seed).integers(0, len(names), (draws, len(names)))
    with np.errstate(invalid="ignore", divide="ignore"):
        s = n[i].sum(1) / k[i].sum(1)
    a = 2.5 / family
    lo, hi, flo, fhi = np.nanpercentile(s, [2.5, 97.5, a, 100 - a])
    return {"delta": float(n.sum() / k.sum()), "ci95": [float(lo), float(hi)],
            "ci_family": [float(flo), float(fhi)], "days": len(names), "n": int(len(num))}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_sha():
    """判決程式同正式係數嘅指紋：dev 過關之後改過任何一個字，就唔准開 12 月。"""
    files = [Path(__file__).with_name(f) for f in ("mix_data.py", "mix_blend.py", "mix_sgm.py", "run.py")]
    files += [NBA / "nba_daily_auto/nba_bonus_sgm.py", NBA / "nba_daily_auto/nba_market_ledger.py", NBA / "nba_identity.py",
              NBA / "nba_minutes.py", NBA / "nba_availability.py"]
    files += [NBA / "nba_engine" / f for f in ("config.json", "model.py", "banker.py", "books.py", "legs.py",
              "minutes_m3_coef.json", "slips/policies.py", "slips/joint.py", "slips/selection.py", "slips/payout.py")]
    return hashlib.sha256("".join(map(sha, files)).encode()).hexdigest()


def record_path():
    root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData/WongChoiControl")
    if not root.is_dir():
        raise DecemberLocked(f"搵唔到 {root}：記錄唔到開封就唔准開")
    return root / "learning/holdout_opens/nba-2026-12.json"


def open_december(approval, files, *, snapshots=None, optional_errors=None):
    """讀 12 月之前先落紀錄；原子建立，第二次一定失敗（中途死機都當已經開咗）。"""
    if not str(approval or "").strip():
        raise DecemberLocked("要寫低 Kelvin 原話先可以開 12 月")
    path = record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o444)
    except FileExistsError:
        raise DecemberLocked(f"2026-12 已經開過，唔准再開：{path}") from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        hashes = {}
        for f in files:
            try:
                contents = Path(f).read_bytes()
                if snapshots and f in snapshots:
                    Path(snapshots[f]).write_bytes(contents)
            except OSError as exc:
                if optional_errors is None or f not in optional_errors:
                    raise
                optional_errors[f] = str(exc)
                continue
            hashes[str(f)] = hashlib.sha256(contents).hexdigest()
        json.dump({"opened_at": datetime.now(timezone.utc).isoformat(), "approval": approval, "code_sha": code_sha(),
                   "files": hashes, "file_errors": {str(k): v for k, v in (optional_errors or {}).items() if v}}, handle, ensure_ascii=False, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    return path
