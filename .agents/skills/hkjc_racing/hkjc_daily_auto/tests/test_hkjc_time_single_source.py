"""AST guard: HKJC card start-time parsing must stay unified on parse_hkjc_card."""
from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
HKJC_ROOT = REPO / ".agents" / "skills" / "hkjc_racing"
CARD_START_TIME_CALLERS = (
    HKJC_ROOT / "hkjc_daily_auto" / "hkjc_daily_schedule.py",
    HKJC_ROOT / "hkjc_daily_auto" / "hkjc_live_results.py",
    HKJC_ROOT / "hkjc_daily_auto" / "hkjc_live_windows.py",
    HKJC_ROOT / "hkjc_daily_auto" / "hkjc_exotic_shadow.py",
    HKJC_ROOT / "hkjc_daily_auto" / "hkjc_tabicl_paper.py",
)

_CARD_TIME_REGEX = re.compile(
    r"(?:開跑時間\s*[:：\[]|時間[^:\n]*[:：].*\\d[^:\n]*:)"
)


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                ids.add(id(node.body[0].value))
    return ids


def _hand_rolled_hkjc_time_parsers(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    docstrings = _docstring_nodes(tree)
    hits: list[str] = []
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _CARD_TIME_REGEX.search(node.value):
                hits.append(f"{path.name}:{node.lineno} {node.value!r}")
    return hits


def _imports_parse_hkjc_card(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return any(
        isinstance(node, ast.ImportFrom)
        and (node.module or "").endswith("learning_racing_time")
        and any(alias.name == "parse_hkjc_card" for alias in node.names)
        for node in ast.walk(tree)
    )


def _candidate_hkjc_files():
    for path in sorted(HKJC_ROOT.rglob("*.py")):
        parts = {part.lower() for part in path.relative_to(HKJC_ROOT).parts}
        if parts & {"tests", "archive", "scratch", "__pycache__"}:
            continue
        yield path


def test_hkjc_racing_has_no_hand_rolled_card_start_time_parser() -> None:
    hits = [hit for path in _candidate_hkjc_files() for hit in _hand_rolled_hkjc_time_parsers(path)]
    assert hits == [], "禁止另寫香港開跑時間解析，請改用 learning_racing_time.parse_hkjc_card:\n" + "\n".join(hits)


def test_hkjc_card_start_time_callers_import_parse_hkjc_card() -> None:
    missing = [str(p.relative_to(REPO)) for p in CARD_START_TIME_CALLERS if not _imports_parse_hkjc_card(p)]
    assert missing == [], f"以下模組必須 import parse_hkjc_card：{missing}"


def test_ast_guard_catches_duplicate_parsers_and_ignores_unrelated_patterns(tmp_path: Path) -> None:
    bad_live = tmp_path / "bad_live.py"
    bad_live.write_text(
        'import re\nclock = re.search(r"^時間:\\s*(\\d{1,2}):(\\d{2})", text, re.M)\n',
        encoding="utf-8",
    )
    bad_reflector = tmp_path / "bad_reflector.py"
    bad_reflector.write_text(
        'import re\nmatch = re.search(r"^(?:開跑)?時間[:：]\\s*(\\d{1,2}):(\\d{2})", text, re.M)\n',
        encoding="utf-8",
    )
    good_results = tmp_path / "good_results.py"
    good_results.write_text(
        '"""Docstring mentioning 時間: 18:40"""\n'
        'import re\n'
        'time_match = re.search(r"時間\\s*[:：]\\s*([\\s\\S]*?)(?:分段|$)", text)\n',
        encoding="utf-8",
    )
    assert len(_hand_rolled_hkjc_time_parsers(bad_live)) == 1
    assert len(_hand_rolled_hkjc_time_parsers(bad_reflector)) == 1
    assert _hand_rolled_hkjc_time_parsers(good_results) == []
