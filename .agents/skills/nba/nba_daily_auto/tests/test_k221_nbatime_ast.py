"""K221 第二批（NBA）語法樹守衛：歷史截止日同主機時鐘唔准再散寫。

規則：
1. `history_cutoff_day` 全 NBA 只准 `nba_schedule.py` 定義一次；其他地方 import。
2. 「轉美東日期」（`.astimezone(<美東>)`）同 `'America/New_York'` 字面值只准出現喺已知位置，**逐檔數量寫死**；
   未搬嘅位置原因見 docs/plans/2026-12-26-k221-nbatime.md。搬走一處要同時減呢度嘅數。
3. 主機時區時鐘（`date.today()`、`datetime.today()`、冇參數 `datetime.now()`、冇 tz 嘅 `fromtimestamp()`、
   `utcnow()`、冇參數 `.astimezone()`）同樣逐檔數量寫死；`nba_daily_schedule.py` 只准 `_roi_board_text`
   用一次冇參數 `.astimezone()`（攞主機日期嚟對悉尼日期、唔同就出聲）。
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

NBA = Path(__file__).resolve().parents[2]
EASTERN_NAMES = {"NY", "US_EASTERN", "eastern", "ET"}

# 未搬（見 K221 文件）。nba_opportunities.py 已搬 = 0，唔准返嚟。
EXPECTED_EASTERN_CONVERSIONS = {
    "nba_schedule.py": 1,                          # history_cutoff_day 本身（唯一定義）
    "nba_daily_auto/nba_prop_training.py": 1,      # 寫入 ledger model_obs.prop_training（歷史帳）
    "nba_daily_auto/nba_sgm_edge.py": 1,           # 凍結 EXP-20261218-09 forward
    "nba_engine/legs.py": 1,                       # p_3pm_bb 機率
    "nba_espn_stats.py": 1,                        # gamelog 日期（評分輸入）
    "nba_season.py": 2,                            # 季期邊界（另一概念）
    "research/colab_boxscore_context.py": 1,       # Colab 研究
    "research/stat_sweep.py": 1,                   # 研究 dev 切窗
}
EXPECTED_EASTERN_LITERALS = {
    "nba_schedule.py": 1,
    "nba_daily_auto/nba_prop_training.py": 1,
    "nba_daily_auto/nba_sgm_edge.py": 1,
    "nba_engine/legs.py": 1,
    "nba_espn_league.py": 1,                       # 美東收工時間（快取新鮮度，另一概念）
    "nba_espn_lineups.py": 1,
    "nba_espn_stats.py": 2,
    "nba_season.py": 1,
    "research/colab_boxscore_context.py": 1,
    "research/stat_sweep.py": 1,
}
EXPECTED_HOST_CLOCK = {
    "nba_data_extractor/scripts/claw_sportsbet_odds.py": 4,   # 3 個 log 時間 + extraction_time（ledger 當悉尼讀）
    "nba_data_extractor/scripts/nba_extractor.py": 2,         # 季度後備、預設 --date
    "nba_orchestrator.py": 2,                                 # 時間戳、預設 --date
    "nba_reflector/scripts/nba_daily_review_archive.py": 1,
    "nba_reflector/scripts/nba_reflector_orchestrator.py": 3,
    "nba_season.py": 1,
    "nba_steady_policy.py": 1,                                # resume since（政策狀態）
    "nba_espn_http.py": 1,                                    # log 顯示 cooldown 時間
    "nba_daily_auto/nba_daily_schedule.py": 1,                # 只准 _roi_board_text 嘅主機日期對照
}


def _sources():
    for path in sorted(NBA.rglob("*.py")):
        rel = path.relative_to(NBA)
        if "tests" in rel.parts or "__pycache__" in rel.parts or path.name.startswith("test_"):
            continue
        yield rel.as_posix(), ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _is_eastern(node) -> bool:
    if isinstance(node, ast.Name):
        return node.id in EASTERN_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in EASTERN_NAMES
    if isinstance(node, ast.Call):
        return any(isinstance(a, ast.Constant) and a.value == "America/New_York" for a in node.args)
    return False


def _is_datetime_ref(node) -> bool:
    return ((isinstance(node, ast.Name) and node.id in {"datetime", "date"})
            or (isinstance(node, ast.Attribute) and node.attr in {"datetime", "date"}))


def _host_clock(call: ast.Call) -> str | None:
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    bare = not call.args and not call.keywords
    if func.attr == "today" and bare and _is_datetime_ref(func.value):
        return "today()"
    if func.attr == "now" and bare and _is_datetime_ref(func.value):
        return "now()"
    if func.attr in {"utcnow", "utcfromtimestamp"} and _is_datetime_ref(func.value):
        return func.attr
    if (func.attr == "fromtimestamp" and _is_datetime_ref(func.value) and len(call.args) < 2
            and not any(k.arg == "tz" for k in call.keywords)):
        return "fromtimestamp(no tz)"
    if func.attr == "astimezone" and bare:
        return "astimezone()"
    return None


def _enclosing_functions(tree):
    # ast.walk 係闊度優先：外層 def 先行，內層後行覆寫 = 最內層函數名
    owner = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(fn):
                if child is not fn:
                    owner[id(child)] = fn.name
    return owner


def test_history_cutoff_day_defined_once_in_nba_schedule():
    defs = [(rel, node.lineno) for rel, tree in _sources() for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "history_cutoff_day"]
    assert [rel for rel, _ in defs] == ["nba_schedule.py"], defs


def test_eastern_date_conversions_only_at_known_places():
    conversions, literals, outside = Counter(), Counter(), []
    for rel, tree in _sources():
        owner = _enclosing_functions(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "astimezone" and node.args and _is_eastern(node.args[0])):
                conversions[rel] += 1
                if rel == "nba_schedule.py" and owner.get(id(node)) != "history_cutoff_day":
                    outside.append(node.lineno)
            if isinstance(node, ast.Constant) and node.value == "America/New_York":
                literals[rel] += 1
                if rel == "nba_schedule.py" and owner.get(id(node)) != "history_cutoff_day":
                    outside.append(node.lineno)
    assert dict(conversions) == EXPECTED_EASTERN_CONVERSIONS
    assert dict(literals) == EXPECTED_EASTERN_LITERALS
    assert outside == [], "nba_schedule.py 美東轉換只准喺 history_cutoff_day"
    assert "nba_opportunities.py" not in conversions and "nba_opportunities.py" not in literals


def test_host_timezone_clock_only_at_known_places():
    found, schedule_hits = Counter(), []
    for rel, tree in _sources():
        owner = _enclosing_functions(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (kind := _host_clock(node)):
                found[rel] += 1
                if rel == "nba_daily_auto/nba_daily_schedule.py":
                    schedule_hits.append((kind, owner.get(id(node))))
    assert dict(found) == EXPECTED_HOST_CLOCK
    assert schedule_hits == [("astimezone()", "_roi_board_text")]
