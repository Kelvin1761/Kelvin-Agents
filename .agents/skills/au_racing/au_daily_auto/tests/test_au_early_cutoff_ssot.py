"""K221 第二批：澳洲 10:30 截價規則單一真源（au_early_prices.CUTOFF / before_cutoff）測試與 AST 守衛。"""
from __future__ import annotations

import ast
from collections import Counter
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

import pytest

AU_DAILY_AUTO = Path(__file__).resolve().parents[1]
AU_RACING = AU_DAILY_AUTO.parent
AU_SCRIPTS = AU_RACING / "au_wong_choi_auto" / "scripts"
for _p in (str(AU_DAILY_AUTO), str(AU_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import au_daily_schedule as schedule  # noqa: E402
import au_early_prices  # noqa: E402
import au_exotic_shadow as shadow  # noqa: E402

DEFINING_FILES = {"au_early_prices.py"}
# 另一張單改緊，K221 第二批禁止修改；詳見 docs/plans/2026-12-26-k221-autime.md。
# 只容許已知函數內已知數量；同檔新增判斷仍會報錯。
PENDING_ALLOWLIST = {
    ("au_benter_stage2.py", "select_sb_quote", "hardcoded hour=10, minute=30"): 1,
    ("au_refund_pick.py", "run_for_meeting", "hardcoded time(10, 30)"): 1,
    ("au_refund_pick.py", "settle_meeting", "hardcoded time(10, 30)"): 1,
    ("au_daily_schedule.py", "step_exotic_shadow", "hardcoded (10, 30) tuple"): 1,
    ("au_exotic_shadow.py", "worker", "imports AU_EXOTIC_START_HM instead of au_early_prices"): 1,
}



def _clock_for(fixed_dt: datetime):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_dt.astimezone(tz) if tz is not None else fixed_dt

    return Clock


def _const_int(node: ast.AST) -> int | None:
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    return None


def _find_cutoff_violations(tree: ast.AST) -> list[tuple[int, str]]:
    violations: list[tuple[int, str]] = []
    aliases = {alias.asname or alias.name for node in ast.walk(tree)
               if isinstance(node, ast.ImportFrom) and node.module == "datetime"
               for alias in node.names if alias.name in {"time", "datetime"}}
    for node in ast.walk(tree):
        if isinstance(node, ast.BoolOp):
            attrs = {(n.left.attr, _const_int(n.comparators[0])) for n in ast.walk(node)
                     if isinstance(n, ast.Compare) and isinstance(n.left, ast.Attribute)
                     and len(n.comparators) == 1}
            if ("hour", 10) in attrs and ("minute", 30) in attrs:
                violations.append((node.lineno, "hardcoded hour and minute comparisons"))
        if isinstance(node, ast.Compare):
            tuples = [x for x in [node.left, *node.comparators] if isinstance(x, ast.Tuple) and len(x.elts) == 2]
            if any(tuple(_const_int(e) for e in x.elts) == (10, 30) for x in tuples):
                violations.append((node.lineno, "hardcoded (10, 30) tuple"))
        elif isinstance(node, ast.Call):
            if (isinstance(node.func, ast.Attribute) and node.func.attr == "fromisoformat"
                    and isinstance(node.func.value, (ast.Name, ast.Attribute))
                    and getattr(node.func.value, "id", getattr(node.func.value, "attr", "")) == "time"
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "10:30"):
                violations.append((node.lineno, "hardcoded time.fromisoformat"))
            kw = {k.arg: _const_int(k.value) for k in node.keywords if k.arg is not None}
            if kw.get("hour") == 10 and kw.get("minute") == 30:
                violations.append((node.lineno, "hardcoded hour=10, minute=30"))
            else:
                func = node.func
                is_time_ctor = (
                    (isinstance(func, ast.Name) and func.id in ({"time", "datetime"} | aliases))
                    or (isinstance(func, ast.Attribute) and func.attr in {"time", "datetime"})
                )
                if is_time_ctor and len(node.args) >= 2:
                    args = [_const_int(arg) for arg in node.args]
                    if args[:2] == [10, 30] or (len(args) >= 5 and args[3:5] == [10, 30]):
                        violations.append((node.lineno, "hardcoded time(10, 30)"))
        elif isinstance(node, ast.ImportFrom):
            if any(alias.name == "AU_EXOTIC_START_HM" for alias in node.names):
                violations.append((node.lineno, "imports AU_EXOTIC_START_HM instead of au_early_prices"))
        elif isinstance(node, ast.Attribute) and node.attr == "AU_EXOTIC_START_HM":
            violations.append((node.lineno, "references AU_EXOTIC_START_HM instead of au_early_prices"))
    return violations


def _production_files():
    for path in sorted(AU_RACING.rglob("*.py")):
        parts = [p.lower() for p in path.relative_to(AU_RACING).parts]
        if "tests" in parts or "__pycache__" in parts:
            continue
        if any(p.startswith("archive") or p.startswith("scratch") for p in parts):
            continue
        if path.name in DEFINING_FILES:
            continue
        yield path


def test_forward_cutoff_keeps_original_behavior(monkeypatch, tmp_path):
    class RunLog:
        def __init__(self):
            self.steps = []
        def step(self, *args, **kwargs):
            self.steps.append((args, kwargs))

    calls = []
    monkeypatch.setattr(schedule, "run_cmd", lambda *a, **k: (calls.append(1) or (0, '{"status":"sealed"}')))
    monkeypatch.setattr(au_early_prices, "CUTOFF", time(11, 0))
    day = date(2026, 12, 19)
    for minute, expected in [(29, 0), (30, 1), (45, 2)]:
        monkeypatch.setattr(schedule, "datetime", _clock_for(datetime(2026, 12, 19, 10, minute, tzinfo=au_early_prices.SYD)))
        schedule.step_exotic_shadow(RunLog(), day)
        assert len(calls) == expected
    seen = []
    (tmp_path / "2026-12-19 Venue Race 1-1").mkdir()
    monkeypatch.setattr(shadow, "run_for_meeting", lambda path, now, *, outcome: (seen.append(path), outcome.update(sealed=1)))
    monkeypatch.setattr(shadow.time, "time", lambda: 1000000.0)
    monkeypatch.setattr(shadow.subprocess, "run", lambda *args, **kwargs: None)
    assert shadow.worker(tmp_path, datetime(2026, 12, 19, 10, 29, tzinfo=au_early_prices.SYD)) == "skipped_before_cutoff"
    assert shadow.worker(tmp_path, datetime(2026, 12, 19, 10, 45, tzinfo=au_early_prices.SYD)) == "sealed"
    assert len(seen) == 1


def test_no_duplicate_1030_cutoff_logic_in_au_racing():
    found = Counter()
    for path in _production_files():
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for lineno, reason in _find_cutoff_violations(tree):
            containing = [n for n in functions if n.lineno <= lineno <= n.end_lineno]
            function = min(containing, key=lambda n: n.end_lineno - n.lineno).name if containing else "<module>"
            found[(path.name, function, reason)] += 1
    assert found == Counter(PENDING_ALLOWLIST), f"截點重複判斷有變：{found - Counter(PENDING_ALLOWLIST)}；例外已消失：{Counter(PENDING_ALLOWLIST) - found}"


def test_ast_guard_catches_synthetic_violations():
    samples = [
        "if (now.hour, now.minute) < (10, 30): pass\n",
        "cutoff = datetime.combine(day, time(10, 30), syd)\n",
        "cutoff = datetime.combine(day, dmin, syd).replace(hour=10, minute=30)\n",
        "from fixed_q_evidence import AU_EXOTIC_START_HM\n",
        "if now.hour < 10 or (now.hour == 10 and now.minute < 30): pass\n",
        "from datetime import time as dt_time\nx = dt_time(10, 30)\n",
        "x = datetime(y, m, d, 10, 30)\n",
        "x = datetime.datetime(y, m, d, 10, 30)\n",
        "x = dt.datetime(y, m, d, 10, 30)\n",
        'x = time.fromisoformat("10:30")\n',
    ]
    for src in samples:
        assert _find_cutoff_violations(ast.parse(src)), f"AST guard missed: {src!r}"


def test_ast_guard_ignores_unrelated_tuple():
    assert not _find_cutoff_violations(ast.parse("timeout=(10, 30)"))


def test_worker_preserves_utc_wall_clock_behavior(tmp_path, monkeypatch):
    meeting = tmp_path / "2026-12-18 Venue Race 1-1"
    meeting.mkdir()
    seen = []
    monkeypatch.setattr(shadow, "run_for_meeting", lambda path, now, *, outcome: (seen.append(path), outcome.update(sealed=1)))
    monkeypatch.setattr(shadow.time, "time", lambda: 1000000.0)
    monkeypatch.setattr(shadow.subprocess, "run", lambda *args, **kwargs: None)
    assert shadow.worker(tmp_path, datetime(2026, 12, 18, 23, 29, 59, tzinfo=timezone.utc)) == "sealed"
    assert seen == [meeting]
    assert shadow.worker(tmp_path, datetime(2026, 12, 19, 0, 15, tzinfo=timezone.utc)) == "skipped_before_cutoff"
