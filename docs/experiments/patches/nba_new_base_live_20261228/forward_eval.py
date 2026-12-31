"""EXP-20261224-47 新底撤回監察。

每條線用首個有雙邊報價嘅賽前 production snapshot。每條雙邊有價線只計一次，
比較封存嘅 p_official − p_final log-loss。退舊場照計差 0。
首 60 個已結算賽日一次終判，整日重抽，95% 下界 > 0 建議撤回。
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import json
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

from nba_engine.new_base import POPULATION_REASONS
from frozen_specs import NBA
from frozen_verdict import UNJUDGED, read, write
from nba_market_ledger import (
    _aware as _time, _excluded, _leg_key, _match_game, _pre_tip, iter_ledger_file,
    no_prediction_exclusions, results_brief_for, settlement_candidates,
)
from nba_results_brief import current_brief_bytes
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


# EXP-20261231-01（WC_NBA_ABSENCE_BASE=1）之後：正式來源可以係第二模型。呢個監察仍然只比較
# 「現行新底 對 舊底」：讀入時用同一行封存嘅 p_official_new_base 頂返 p_official，L 機率同欄位一律唔入樣本。
# 門檻、日數、判決、已封存結果檔全部唔郁。
ABSENCE_SOURCE = "new_base_absence"
ABSENCE_KEYS = ("p_new_base_absence", "p_official_new_base", "absence_status", "absence_model_id")


def _current_base_view(row):
    if not isinstance(row, dict) or row.get("row_type") not in ("model_obs", "ou_model_obs"):
        return row
    if not any(key in row for key in ABSENCE_KEYS) and row.get("official_source") != ABSENCE_SOURCE:
        return row                                    # 開關前嘅行：原樣（逐位同之前一樣）
    if row.get("official_source") == "excluded":
        return row  # 保留 L 欄，一併核對剔除紀錄。
    view = {k: v for k, v in row.items() if k not in ABSENCE_KEYS}
    current = row.get("p_official_new_base")
    if row.get("official_source") == ABSENCE_SOURCE:
        if row.get("absence_status") != "used" or not _number(current, 0, 1):
            raise ValueError("absence row without current-base probability")
        view.update(official_source="new_base", p_official=current)
    elif "p_official_new_base" in row and current != row.get("p_official"):
        raise ValueError("conflicting current-base probability")
    return view


def _population_excluded(over, under):
    if "excluded" not in (over.get("official_source"), under.get("official_source")):
        return False
    reason = over.get("official_reason")
    if (reason not in POPULATION_REASONS or under.get("official_reason") != reason
            or over.get("absence_status") != under.get("absence_status")):
        raise ValueError("conflicting population exclusion")
    for row in (over, under):
        if (row.get("official_source") != "excluded" or "p_official" not in row
                or any(row.get(k) is not None for k in ("p_new_base", "p_official", "p_new_base_absence",
                                                         "p_official_new_base", "absence_model_id"))
                or ("absence_status" in row and row["absence_status"] != "excluded")):
            raise ValueError("invalid excluded observation")
    a, b = over.get("p_final"), under.get("p_final")
    if not (_number(a, 0, 1) and _number(b, 0, 1) and abs(a + b - 1) <= .00011):
        raise ValueError("invalid two-way probabilities")
    return True


def _validate_pair(over, under):
    """核對雙邊封存。合資格回 True，有效嘅球員剔除回 False。"""
    if not all(_number(r.get("price_at_model"), 1.01) for r in (over, under)):
        raise ValueError("invalid two-way quote")
    if any(over.get(k) != under.get(k) for k in ("team", "player_id", "tip_off")):
        raise ValueError("conflicting two-way identity")
    if _population_excluded(over, under):
        return False
    source = over.get("official_source")
    if source not in ("legacy", "new_base") or source != under.get("official_source"):
        raise ValueError("conflicting official sources")
    for field in ("p_official", "p_final"):
        a, b = over.get(field), under.get(field)
        if not (_number(a, 0, 1) and _number(b, 0, 1) and abs(a + b - 1) <= .00011):
            raise ValueError("invalid two-way probabilities")
    if source == "legacy" and over["p_official"] != over["p_final"]:
        raise ValueError("conflicting fallback probability")
    return True


def _check_settlement(result, tip):
    if not result or _time(result["settled_at"]) < tip:
        raise ValueError("invalid or conflicting settlement")
    if result["outcome"] != "void":
        hit = result["actual"] > result["line"]
        if result.get("side") == "under":
            hit = not hit
        if result["outcome"] != ("hit" if hit else "miss") or result.get("y") != int(hit):
            raise ValueError("conflicting verified result")


def _delta(over, result):
    if result["outcome"] == "void":
        return None
    new, old = over["p_official"], over["p_final"]
    hit = result["outcome"] == "hit"

    def loss(p):
        p = min(max(p, 1e-9), 1 - 1e-9)
        return -math.log(p) if hit else -math.log1p(-p)

    return loss(new) - loss(old)


def _result_games(analysis, day):
    """只讀結算器所用嘅當日完場檔；未歸檔、未齊場次時等下一輪。"""
    if analysis is None:
        return None
    brief = None
    for folder in Path(analysis).glob(f"{day} NBA Analysis*"):
        path = results_brief_for(folder, day)
        try:
            raw = current_brief_bytes(path)
            if raw is None:
                return []
            candidate = json.loads(raw)
        except FileNotFoundError:
            continue
        if (not isinstance(candidate, dict) or candidate.get("_version") != "RESULTS_BRIEF_V1"
                or candidate.get("date") != path.stem.removeprefix("Results_Brief_")
                or not isinstance(candidate.get("games"), list)):
            raise ValueError("invalid results brief or date")
        if brief is not None and brief != candidate:
            raise ValueError("conflicting results briefs")
        brief = candidate
    return brief["games"] if brief and not brief.get("index_partial") else []


def _awaiting_settlement(analysis, day, rows, excluded, settled, unresolved):
    """欠結算只可以喺完場盒分證實嗰隻腳冇可計賽果時略過，之後每次都重讀。"""
    games = _result_games(analysis, day)
    if not games:
        return True
    from nba_reflector.scripts.verify_props_hits import verify_legs
    candidates = settlement_candidates(rows, excluded, {key[1:] for key in settled})
    for key in unresolved:
        _, tag, _, market, _, _ = key
        game = _match_game(tag, games)
        if not game or not game.get("players") or game.get("sydney_date") != day:
            return True
        leg, = verify_legs([{**candidates[key[1:]], "stat": market}], game)
        if leg.get("outcome") == "void":
            continue
        if leg["status"] not in ("⚠️ PLAYER_NOT_FOUND", "⚠️ STAT_NOT_FOUND"):
            return True  # 包括有分可計但帳本未寫；一定要等正式結算。
    return False


def _day(day, rows, analysis=None):
    excluded = no_prediction_exclusions(rows)
    trial, settled = False, {}
    sides = defaultdict(dict)
    contradictions = set()
    for row in rows:
        if row.get("target_date") != day:
            continue
        row = _current_base_view(row)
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
        if kind not in ("model_obs", "ou_model_obs") or not (pub := _publication(row)):
            continue
        trial |= "p_official" in row or "official_source" in row
        if kind == "ou_model_obs" and _number(row.get("line"), .5) and row["line"] % 1 == .5:
            pair = sides[pub, key[:-1]]
            side = key[-1]
            previous = pair.setdefault(side, row)
            same = ("price_at_model", "p_final", "p_official", "official_source", "player_id", "team")
            if row.get("official_source") == "excluded":
                same += ("official_reason", "p_new_base", *ABSENCE_KEYS)
            if any(previous.get(k) != row.get(k) for k in same):
                if "p_official" in previous or "p_official" in row:
                    contradictions.add((pub, key[:-1]))
    if not trial:
        return None
    losses, seen = [], set()
    incomplete = set()
    unresolved = []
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
        result = settled.get((*key, "over"))
        inverse = settled.get((*key, "under"))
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
    return {"days": len(days), "checkpoint": {"days": NEED}, "ready": len(days) == NEED,
            **(details or {})}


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
