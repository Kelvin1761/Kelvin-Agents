"""首次 forward 判決用嘅歷史重跑核對。judge 只用傳入嘅證據，凍結後毋須再讀登記檔。"""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

REGISTRY = Path(__file__).with_name("rollback_history.json")
# 首版協議所比較嘅模型／規則版本。回放可用獨立 runner，模型要來自呢個 checkout。
MODEL_COMMIT = "81f1cf09b515c545695b4575b059fa785ea53e32"
ROLLBACK, PASS, UNDECIDED = "建議撤回", "達標", "未分到，維持現狀"


def load_history(key):
    try:
        doc = json.loads(REGISTRY.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and doc.get("schema") == "rollback-history/v1":
            rows = doc.get("tests", {}).get(key)
            if isinstance(rows, list):
                return rows
    except (OSError, ValueError, AttributeError):
        pass
    return []


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _interval(ci):
    return (isinstance(ci, (list, tuple)) and len(ci) == 2 and all(map(_number, ci))
            and ci[0] <= ci[1])


def judge(key, experiment, metric, estimate, ci, *, harm, passed, since, history,
          boundary=0., version=MODEL_COMMIT, required_lower=None):
    """passed 係原本達標條件。零／門檻相等都唔算有害。since 係 forward 樣本起點。"""
    if harm not in ("above", "below"):
        raise ValueError("unknown harmful direction")

    def harmful(point, bounds):
        if not _number(point) or not _interval(bounds):
            return False
        if required_lower is not None and bounds[0] >= required_lower:
            return False
        edge = min(point, bounds[0]) if harm == "above" else max(point, bounds[1])
        if boundary and math.isclose(edge, boundary, abs_tol=1e-12, rel_tol=0):
            return False
        return edge > boundary if harm == "above" else edge < boundary

    adverse = harmful(estimate, ci)
    state, note, record = UNDECIDED, UNDECIDED, None
    if adverse:
        matches = [r for r in history if isinstance(r, dict) and
                   (r.get("key"), r.get("experiment"), r.get("metric"), r.get("harm"), r.get("version", MODEL_COMMIT),
                    r.get("commit")) == (key, experiment, metric, harm, version, MODEL_COMMIT)]
        if len(matches) == 1:
            r = matches[0]
            try:
                dates = r["date_range"]
                if not isinstance(dates, list):
                    raise ValueError("date_range must be a list")
                start, end = map(date.fromisoformat, dates)
                if (start <= end < date.fromisoformat(since)
                        and isinstance(r["corpus"], str) and r["corpus"].strip()
                        and _number(r["estimate"]) and _interval(r["ci95"])):
                    record = r
            except (ValueError, KeyError, TypeError):
                pass
        if record is None:
            note = "未分到（未有歷史重跑），維持現狀；請用同版本歷史資料重跑"
        elif harmful(record["estimate"], record["ci95"]):
            state = note = ROLLBACK
        else:
            note = "未分到，維持現狀；歷史重跑未確認同向傷害"
    elif (_number(estimate) and _interval(ci) and passed
          and (max(estimate, ci[1]) < 0 if harm == "above" else min(estimate, ci[0]) > 0)):
        state = note = PASS
    if _interval(ci):
        note += f"；{metric} forward 95% CI [{ci[0]:+.6g}, {ci[1]:+.6g}]"
    else:
        note += "；未有有效 forward 95% CI"
    if record:
        note += f"；歷史 {record['corpus']} 95% CI {record['ci95']}"
    return {"state": state, "note": note, "history": record, "forward_harm": adverse}


def assess(key, *args, **kwargs):
    return judge(key, *args, history=load_history(key), **kwargs)


# 對應各 evaluator 嘅固定整卡比較；驗凍結檔時用同一份定義。
NBA_RULES = {
    "featured_backfill": ("EXP-20261222-42", "roi", "2026-12-23", -.05),
    "featured_v2_rollback": ("EXP-20261220-01", "v2_minus_v1_roi", "2026-12-22", 0.),
    "featured_v3_points": ("EXP-20261223-14", "v3_minus_v2_roi", "2026-12-24", 0.),
}


def nba_judgment(key, estimate, ci, history):
    experiment, metric, since, boundary = NBA_RULES[key]
    return judge(key, experiment, metric, estimate, ci, harm="below", boundary=boundary,
                 passed=_interval(ci) and ci[0] > 0, since=since, history=history,
                 required_lower=-.05 if key == "featured_v2_rollback" else None)


def fixed_rule_judgment(key, experiment, since, result, metrics):
    """沿用 v3 登記嘅勝出／退步指標。只准同一個退步指標嘅兩段 CI 共同支持撤回。"""
    from model_evaluation_decision import METRIC_DIRECTIONS

    history = load_history(key)
    win = result["win"]
    choices = []
    for group in ("primary", "ranking"):
        for metric, evidence in result[group].items():
            if metric in metrics:
                choices.append(judge(key, experiment, metric, evidence["delta"],
                                     [evidence["ci_low"], evidence["ci_high"]],
                                     harm="below" if METRIC_DIRECTIONS[metric] else "above",
                                     passed=False, since=since, history=history))
    for decision in choices:
        if decision["state"] == ROLLBACK:
            return decision
    for decision in choices:
        if decision["forward_harm"] and decision["history"] is None:
            return decision
    for decision in choices:
        if decision["forward_harm"]:
            return decision
    if choices and not win:
        return choices[0]
    return {"state": PASS if win else UNDECIDED, "note": PASS if win else UNDECIDED,
            "history": None, "forward_harm": False}
