"""EXP-20261231-01 第二新底（21:00 傷停份額 L 臂）撤回監察。開 Telegram／判決之前寫死，之後唔改；要改就開新版本。

配對：每條雙邊有價線（.5 線）用首個有雙邊報價嘅賽前 production snapshot，計
  Δ = log-loss(p_official) − log-loss(p_official_new_base)
p_official = 正式機率（用咗第二模型時係 L 臂）；p_official_new_base = 同一 snapshot 現行新底會出嘅正式機率（封存對照）。
第二模型退回現行新底、或者成場退舊底嘅線，兩個機率一樣，照計 Δ = 0（同 NEW_BASE_60 一樣口徑）。
只計開關打開之後：只有帶 absence_status 嘅行先入（開關關住時 ledger 冇呢欄）；冇呢類行嘅日子唔當賽日。
判決（預先寫死）：首 60 個已結算賽日一次終判，整日重抽 2,000 次（seed 20261231），
  95% 下界 > 0（顯著變差）= 建議撤回（WC_NBA_ABSENCE_BASE=0，Kelvin 決定）；其餘（跨零或者更好）= 維持。
永遠唔會自動改模型或者開關。凍結結果：<reports>/EXP-20261231-01-ABSENCE_BASE_60-result.json
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import importlib.util
import math
from pathlib import Path
import random
import sys

REPO = Path(__file__).resolve().parents[4]
for directory in (REPO, REPO / ".agents/skills/nba", REPO / "Horse_Racing_Dashboard/backend",
                  REPO / ".agents/skills/nba/nba_daily_auto",
                  REPO / ".agents/skills/shared_wong_choi"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from frozen_specs import NBA  # noqa: E402
from frozen_verdict import UNJUDGED, read, write  # noqa: E402
from nba_market_ledger import _aware as _time, _excluded, _leg_key, iter_ledger_file, no_prediction_exclusions  # noqa: E402
from services.nba_tracking import _verified_settlement  # noqa: E402

# 同 NEW_BASE_60 共用嘅時點／結算檢查（封存檔，只讀）
_spec = importlib.util.spec_from_file_location(
    "_nba_new_base_forward_ref", REPO / "docs/experiments/patches/nba_new_base_live_20261228/forward_eval.py")
_ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ref)
_publication, _check_settlement, _awaiting_settlement = _ref._publication, _ref._check_settlement, _ref._awaiting_settlement

# START = 開關第一日（WC_NBA_ABSENCE_BASE=1 由 2027-01-01 起），上線前登記，之後唔改。
EXP, TEST, START = "EXP-20261231-01", "ABSENCE_BASE_60", "2027-01-01"
NEED, SEED, DRAWS = 60, 20261231, 2000
SOURCES = ("legacy", "new_base", "new_base_absence")


def _number(value, lower, upper=math.inf):
    return type(value) in (int, float) and math.isfinite(value) and lower <= value <= upper


def _switched_on(row):
    return isinstance(row.get("absence_status"), str) and bool(row["absence_status"])


def _validate_pair(over, under):
    if not all(_number(r.get("price_at_model"), 1.01) for r in (over, under)):
        raise ValueError("invalid two-way quote")
    if any(over.get(k) != under.get(k) for k in ("team", "player_id", "tip_off", "absence_status")):
        raise ValueError("conflicting two-way identity")
    if _ref._population_excluded(over, under):
        return False
    source = over.get("official_source")
    if source not in SOURCES or source != under.get("official_source"):
        raise ValueError("conflicting official sources")
    if (source == "new_base_absence") != (over.get("absence_status") == "used"):
        raise ValueError("conflicting absence status")
    for field in ("p_official", "p_official_new_base"):
        a, b = over.get(field), under.get(field)
        if not (_number(a, 0, 1) and _number(b, 0, 1) and abs(a + b - 1) <= .00011):
            raise ValueError("invalid two-way probabilities")
    if source != "new_base_absence" and over["p_official"] != over["p_official_new_base"]:
        raise ValueError("conflicting fallback probability")
    return True


def _delta(over, result):
    if result["outcome"] == "void":
        return None
    new, old = over["p_official"], over["p_official_new_base"]
    hit = result["outcome"] == "hit"

    def loss(p):
        p = min(max(p, 1e-9), 1 - 1e-9)
        return -math.log(p) if hit else -math.log1p(-p)

    return loss(new) - loss(old)


def _day(day, rows, analysis=None):
    excluded = no_prediction_exclusions(rows)
    trial, settled = False, {}
    sides = defaultdict(dict)
    contradictions = set()
    for row in rows:
        if row.get("target_date") != day:
            continue
        tag = row.get("game_tag")
        if not tag or _excluded(row, excluded):
            continue
        kind = row.get("row_type")
        key = _leg_key(row)
        if kind == "settlement":
            if row.get("outcome") not in ("hit", "miss", "void") or not _verified_settlement(row):
                settled[key] = {}
                continue
            prior = settled.setdefault(key, row)
            if any(prior.get(k) != row.get(k) for k in ("actual", "outcome", "y")):
                settled[key] = {}
        if kind not in ("model_obs", "ou_model_obs") or not _switched_on(row) or not (pub := _publication(row)):
            continue
        trial = True
        if kind == "ou_model_obs" and _number(row.get("line"), .5) and row["line"] % 1 == .5:
            pair = sides[pub, key[:-1]]
            previous = pair.setdefault(key[-1], row)
            same = ("price_at_model", "p_official", "p_official_new_base", "official_source", "absence_status", "player_id", "team")
            if row.get("official_source") == "excluded":
                same += ("official_reason", "p_final", "p_new_base", "p_new_base_absence", "absence_model_id")
            if any(previous.get(k) != row.get(k) for k in same):
                contradictions.add((pub, key[:-1]))
    if not trial:
        return None
    losses, seen, incomplete, unresolved = [], set(), set(), []
    for (pub, key), pair in sorted(sides.items()):
        if key in seen:
            continue
        over, under = pair.get("over"), pair.get("under")
        if not over or not under:
            incomplete.add(key)
            continue
        seen.add(key)
        if (pub, key) in contradictions:
            raise ValueError(f"conflicting observations: {key}")
        if not _validate_pair(over, under):
            continue
        result, inverse = settled.get((*key, "over")), settled.get((*key, "under"))
        tip = _time(over["tip_off"])
        for row in (result, inverse):
            if row is not None:
                _check_settlement(row, tip)
        if result is None:
            unresolved.append((*key, "over"))
            continue
        if inverse is not None and (inverse.get("actual") != result.get("actual") or
                inverse.get("outcome") != {"hit": "miss", "miss": "hit", "void": "void"}[result["outcome"]] or
                inverse.get("y") != {"hit": 0, "miss": 1, "void": None}[result["outcome"]]):
            raise ValueError(f"conflicting settlements: {key}")
        value = _delta(over, result)
        if value is not None:
            losses.append(value)
    if incomplete - seen:
        raise ValueError(f"incomplete two-way observation: {min(incomplete - seen)}")
    pending = bool(unresolved) and _awaiting_settlement(analysis, day, rows, excluded, settled, unresolved)
    return math.fsum(losses), len(losses), len(unresolved), pending


def _days(ledger, analysis=None):
    used, unsettled = {}, {}
    for path in sorted(Path(ledger).glob("????-??-??.jsonl")):
        day = path.stem
        if day < START:
            continue
        try:
            if date.fromisoformat(day).isoformat() != day:
                continue
        except ValueError:
            continue
        try:
            rows = list(iter_ledger_file(path, strict=True))
            if not rows or any(r.get("target_date") != day for r in rows):
                raise ValueError("invalid ledger row/date")
            result = _day(day, rows, analysis)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            return used, {"blocked_reason": f"阻塞：{day} {exc}", "unsettled_lines": unsettled}
        if result is None:
            continue
        total, n, unresolved, pending_game = result
        if unresolved:
            unsettled[day] = unresolved
        if pending_game:
            return used, {"missing": {"date": day, "reason": "pending_settlement"}, "unsettled_lines": unsettled}
        if n:
            used[day] = (total, n)
        if len(used) == NEED:
            break
    return used, {"unsettled_lines": unsettled}


def _progress(days, details=None):
    return {"days": len(days), "checkpoint": {"days": NEED}, "ready": len(days) == NEED, **(details or {})}


def status(ledger, analysis=None):
    return {TEST: _progress(*_days(ledger, analysis))}


def evaluate(ledger, analysis, out_dir, *, only=None):
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f"{EXP}-{TEST}-result.json"
    frozen = read(path, NBA[TEST])
    if frozen.state != UNJUDGED:
        return {TEST: frozen.result if frozen.valid else {"error": frozen.note()}}
    days, details = _days(ledger, analysis)
    progress = _progress(days, details)
    if not progress["ready"]:
        return {TEST: {"status": "not_ready", **progress}}

    def delta(values):
        return math.fsum(total for total, _ in values) / sum(n for _, n in values)

    values = list(days.values())
    rng = random.Random(SEED)
    draws = sorted(delta(rng.choices(values, k=NEED)) for _ in range(DRAWS))
    ci = [draws[50], draws[1949]]
    result = {"experiment": EXP, "test": TEST, "evaluated_at": datetime.now(timezone.utc).isoformat(),
              "progress": progress, "days": len(days), "used_days": list(days),
              "n_legs": sum(n for _, n in values), "delta_new_minus_old": delta(values), "ci95": ci,
              "verdict": NBA[TEST].recompute({"days": len(days), "used_days": list(days), "ci95": ci})}
    frozen = write(path, NBA[TEST], result)
    return {TEST: frozen.result if frozen.valid else {"error": frozen.note()}}
