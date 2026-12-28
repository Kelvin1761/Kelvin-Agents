"""EXP-20261224-47 新底撤回監察。

每條線用首個有雙邊報價嘅賽前 production snapshot。每條雙邊有價線只計一次，
比較封存嘅 p_official − p_final log-loss。退舊場照計差 0。
首 60 個已結算賽日一次終判，整日重抽，95% 下界 > 0 建議撤回。
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import math
from pathlib import Path
import random
import sys

REPO = Path(__file__).resolve().parents[4]
for directory in (REPO / "Horse_Racing_Dashboard/backend",
                  REPO / ".agents/skills/nba/nba_daily_auto",
                  REPO / ".agents/skills/shared_wong_choi"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from frozen_specs import NBA
from frozen_verdict import UNJUDGED, read, write
from nba_market_ledger import _aware as _time, _excluded, _leg_key, _pre_tip, iter_ledger_file, no_prediction_exclusions
from services.nba_tracking import _verified_settlement

EXP, TEST, START = "EXP-20261224-47", "NEW_BASE_60", "2026-12-28"
NEED, SEED, DRAWS = 60, 20261228, 2000


def _number(value, lower, upper=math.inf):
    return type(value) in (int, float) and math.isfinite(value) and lower <= value <= upper


def _publication(row):
    if row.get("snapshot_role") != "production" or not _pre_tip(row):
        return None
    tip = _time(row.get("tip_off"))
    captured = _time(row.get("odds_captured_at"))
    created = _time(row.get("snapshot_created_at"))
    recorded = _time(row.get("recorded_at"))
    snap = row.get("snapshot_id")
    if snap and all((tip, captured, created, recorded)) and captured <= created <= recorded < tip:
        return created, str(snap)
    return None


def _delta(over, under, result):
    if not all(_number(r.get("price_at_model"), 1.01) for r in (over, under)):
        raise ValueError("invalid two-way quote")
    if any(over.get(k) != under.get(k) for k in ("team", "player_id", "tip_off")):
        raise ValueError("conflicting two-way identity")
    source = over.get("official_source")
    if source not in ("legacy", "new_base") or source != under.get("official_source"):
        raise ValueError("conflicting official sources")
    for field in ("p_official", "p_final"):
        a, b = over.get(field), under.get(field)
        if not (_number(a, 0, 1) and _number(b, 0, 1) and abs(a + b - 1) <= .00011):
            raise ValueError("invalid two-way probabilities")
    new, old = over["p_official"], over["p_final"]
    if source == "legacy" and new != old:
        raise ValueError("conflicting fallback probability")
    if result["outcome"] == "void":
        return None
    hit = result["actual"] > over["line"]
    if result["outcome"] != ("hit" if hit else "miss") or result.get("y") != int(hit):
        raise ValueError("conflicting verified result")

    def loss(p):
        p = min(max(p, 1e-9), 1 - 1e-9)
        return -math.log(p) if hit else -math.log1p(-p)

    return loss(new) - loss(old)


def _day(day, rows):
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
        if kind == "settlement" and row.get("outcome") in ("hit", "miss", "void") and _verified_settlement(row):
            prior = settled.setdefault(key, row)
            if (prior.get("actual"), prior.get("outcome"), prior.get("y")) != (row.get("actual"), row.get("outcome"), row.get("y")):
                settled[key] = {}
        if kind not in ("model_obs", "ou_model_obs") or not (pub := _publication(row)):
            continue
        trial |= "p_official" in row or "official_source" in row
        if kind == "ou_model_obs" and _number(row.get("line"), .5) and row["line"] % 1 == .5:
            pair = sides[pub, key[:-1]]
            side = key[-1]
            previous = pair.setdefault(side, row)
            same = ("price_at_model", "p_final", "p_official", "official_source", "player_id", "team")
            if any(previous.get(k) != row.get(k) for k in same):
                if "p_official" in previous or "p_official" in row:
                    contradictions.add((pub, key[:-1]))
    if not trial:
        return None
    losses, seen = [], set()
    incomplete = set()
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
        result = settled.get((*key, "over"))
        if not result or _time(result["settled_at"]) < _time(over["tip_off"]):
            raise ValueError(f"awaiting verified settlement: {key}")
        inverse = settled.get((*key, "under"))
        if inverse is not None and (inverse.get("actual") != result.get("actual") or
                inverse.get("outcome") != {"hit": "miss", "miss": "hit", "void": "void"}[result["outcome"]] or
                inverse.get("y") != {"hit": 0, "miss": 1, "void": None}[result["outcome"]]):
            raise ValueError(f"conflicting settlements: {key}")
        value = _delta(over, under, result)
        if value is not None:
            losses.append(value)
    if incomplete - seen:
        raise ValueError(f"incomplete two-way observation: {min(incomplete - seen)}")
    return (math.fsum(losses), len(losses)) if losses else None


def _days(ledger):
    used = {}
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
            result = _day(day, rows)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return used, f"阻塞：{day} {exc}"
        if result:
            used[day] = result
        if len(used) == NEED:
            break
    return used, None


def _progress(days, blocked=None):
    return {"days": len(days), "checkpoint": {"days": NEED}, "ready": len(days) == NEED,
            **({"blocked_reason": blocked} if blocked else {})}


def status(ledger, analysis=None):
    return {TEST: _progress(*_days(ledger))}


def evaluate(ledger, analysis, out_dir, *, only=None):
    if only not in (None, TEST):
        return {}
    path = Path(out_dir) / f"{EXP}-{TEST}-result.json"
    frozen = read(path, NBA[TEST])
    if frozen.state != UNJUDGED:
        return {TEST: frozen.result if frozen.valid else {"error": frozen.note()}}
    days, blocked = _days(ledger)
    progress = _progress(days, blocked)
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
