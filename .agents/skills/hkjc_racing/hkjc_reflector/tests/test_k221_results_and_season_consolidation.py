"""K221 第二批測試：HKJC 官方賽果檔定位／完整性同馬季資料夾分桶單一來源。"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[5]
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import hkjc_build_anomaly_annotations as anomaly  # noqa: E402
import hkjc_results_db as db  # noqa: E402
import sync_hkjc_results_database as sync_db  # noqa: E402


assert Path(db.__file__).resolve() == (SCRIPTS / "hkjc_results_db.py").resolve()


def _write_results(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_find_meeting_results_file_normal_and_indexed(tmp_path: Path) -> None:
    meeting = tmp_path / "2026-09-06_ShaTin"
    local = _write_results(
        meeting / "2026-09-06_ShaTin_全日賽果.json",
        {"1": {"results": [{"horse_no": "1", "pos": "1"}]}},
    )
    assert db.find_meeting_results_file(meeting, results_roots=[]) == local

    other_meeting = tmp_path / "2026-09-09_HappyValley"
    other_meeting.mkdir()
    season_root = tmp_path / "db" / "hkjc results 2026 27"
    indexed = _write_results(
        season_root / "2026-09-09" / "full_day_results.json",
        {"1": {"results": [{"horse_no": "2", "pos": "1"}]}},
    )
    assert db.find_meeting_results_file(other_meeting, results_roots=[season_root]) == indexed
    assert db.find_meeting_results_file(other_meeting, results_roots=[]) is None


def test_find_meeting_results_file_rejects_ambiguous_empty_and_corrupt(tmp_path: Path) -> None:
    ambiguous = tmp_path / "2026-09-06_ShaTin"
    _write_results(ambiguous / "a_全日賽果.json", {"1": {"results": []}})
    _write_results(ambiguous / "b_全日賽果.json", {"1": {"results": []}})
    with pytest.raises(ValueError, match="ambiguous"):
        db.find_meeting_results_file(ambiguous, results_roots=[])

    empty_dir = tmp_path / "2026-09-10_ShaTin"
    empty_dir.mkdir()
    (empty_dir / "2026-09-10_ShaTin_全日賽果.json").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="unreadable or empty"):
        db.find_meeting_results_file(empty_dir, results_roots=[])

    corrupt_dir = tmp_path / "2026-09-13_ShaTin"
    corrupt_dir.mkdir()
    (corrupt_dir / "2026-09-13_ShaTin_全日賽果.json").write_text("{bad json", encoding="utf-8")
    with pytest.raises(ValueError, match="corrupt"):
        db.find_meeting_results_file(corrupt_dir, results_roots=[])

    wrong_type_dir = tmp_path / "2026-09-16_HappyValley"
    _write_results(wrong_type_dir / "2026-09-16_HappyValley_全日賽果.json", [1, 2, 3])
    with pytest.raises(ValueError, match="expected JSON object"):
        db.find_meeting_results_file(wrong_type_dir, results_roots=[])


_RUNNERS = [
    ("1", "浪漫勇士", "麥道朗", "沈集成", "4"),
    ("3", "金鑽貴人", "潘頓", "呂健威", "7"),
    ("6", "加州星球", "布文", "告東尼", "2"),
]


def _race(date_str: str, race_no: int) -> dict:
    """fast_extract_results.extract_race_data 嘅正常輸出格式。"""
    results = [
        {
            "pos": str(pos), "horse_no": no, "horse_name": name, "jockey": jockey,
            "trainer": trainer, "actual_wt": "126", "horse_wt": "1150", "draw": draw,
            "lbw": "-" if pos == 1 else f"{pos - 1}/2", "running_positions": f"{pos} {pos} {pos}",
            "finish_time": f"1:09.{pos}0", "win_odds": f"{pos * 2}.5",
        }
        for pos, (no, name, jockey, trainer, draw) in enumerate(_RUNNERS, start=1)
    ]
    return {
        "dividends": {}, "dividends_verified": False, "going": "好地", "course": "草地 \"A\" 賽道",
        "racedate": date_str.replace("-", "/"), "race_no": race_no, "venue": "ST",
        "results": results, "sectional_times": [], "cumulative_times": [], "incident_report": "",
    }


def _meeting_payload(date_str: str, races: int) -> dict:
    return {str(r): _race(date_str, r) for r in range(1, races + 1)}


def test_sync_meeting_results_never_overwrites_existing_without_explicit_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    target = db_root / "hkjc results 2026 27" / "2026-09-06" / "full_day_results.json"

    meeting = tmp_path / "meetings" / "2026-09-06_ShaTin"
    src = _write_results(meeting / "2026-09-06_ShaTin_全日賽果.json", _meeting_payload("2026-09-06", 6))
    first = db.sync_meeting_results(meeting)
    assert first["status"] == "ok" and first["copied"] == 1 and "notice" not in first
    half_day = target.read_bytes()

    # 正常完整資料再跑一次：同主線一樣 already_present，冇提示
    repeat = db.sync_meeting_results(meeting)
    assert repeat == {**first, "status": "already_present", "copied": 0}
    assert capsys.readouterr().err == ""

    # 來源補齊到 10 場：overwrite=False 唔准覆寫（否則夜更會重建 comprehensive_stats），只出聲
    _write_results(src, _meeting_payload("2026-09-06", 10))
    fuller = db.sync_meeting_results(meeting)
    assert fuller["copied"] == 0 and fuller["status"] == "already_present"
    assert fuller["notice"] == "source_more_complete"
    assert "未覆寫" in capsys.readouterr().err
    assert target.read_bytes() == half_day

    # 來源少過賽果庫：唔覆寫、唔拋錯（主線行為係略過），只出聲
    _write_results(src, _meeting_payload("2026-09-06", 3))
    fewer = db.sync_meeting_results(meeting)
    assert fewer["copied"] == 0 and fewer["notice"] == "source_less_complete"
    assert "未覆寫" in capsys.readouterr().err
    assert target.read_bytes() == half_day

    # 賽果庫已有檔讀壞：都唔自動覆寫，只出聲
    target.write_text("{broken", encoding="utf-8")
    broken = db.sync_meeting_results(meeting)
    assert broken["copied"] == 0 and broken["notice"] == "target_unreadable"
    assert "讀壞" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == "{broken"

    # 人手 overwrite=True 先會覆寫
    _write_results(src, _meeting_payload("2026-09-06", 10))
    forced = db.sync_meeting_results(meeting, overwrite=True)
    assert forced["copied"] == 1 and "notice" not in forced
    assert len(json.loads(target.read_text(encoding="utf-8"))) == 10

    # 多於一份來源檔時報矛盾
    _write_results(meeting / "2026-09-06_ShaTin_dup_全日賽果.json", _meeting_payload("2026-09-06", 1))
    with pytest.raises(ValueError, match="ambiguous"):
        db.sync_meeting_results(meeting)


def test_sync_database_uses_canonical_season_folder_for_august_and_regular_dates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_root = tmp_path / "db"
    monkeypatch.setattr(sync_db, "ensure_results_database_dirs", lambda: {"root": db_root})

    assert sync_db.infer_season_bucket is db.season_folder_name
    assert sync_db.infer_season_bucket("2026-08-15") == "hkjc results 2026 27"
    assert sync_db.infer_season_bucket("2026-11-08") == "hkjc results 2026 27"

    meeting = tmp_path / "2026-08-15_ShaTin"
    _write_results(meeting / "2026-08-15_ShaTin_全日賽果.json", {"1": {"results": []}})
    copies = sync_db.sync_meeting_results(meeting)
    assert len(copies) == 1
    assert (db_root / "hkjc results 2026 27" / "2026-08-15" / "full_day_results.json").is_file()


def test_anomaly_annotations_result_file_for_race_delegates_to_canonical_locator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(anomaly, "get_analysis_archive_root", lambda: tmp_path)

    indexed_path = _write_results(tmp_path / "idx" / "full_day_results.json", {"1": {"results": []}})
    assert anomaly.result_file_for_race({"2026-09-06": indexed_path}, date="2026-09-06", meeting="2026-09-06_ShaTin") == indexed_path

    meeting = tmp_path / "2026-09-09_HappyValley"
    local_path = _write_results(meeting / "2026-09-09_HappyValley_全日賽果.json", {"1": {"results": []}})
    assert anomaly.result_file_for_race({}, date="2026-09-09", meeting="2026-09-09_HappyValley") == local_path
    assert anomaly.result_file_for_race({}, date="2026-09-13", meeting="2026-09-13_ShaTin") is None

    _write_results(meeting / "2026-09-09_HappyValley_extra_全日賽果.json", {"1": {"results": []}})
    with pytest.raises(ValueError, match="ambiguous"):
        anomaly.result_file_for_race({}, date="2026-09-09", meeting="2026-09-09_HappyValley")


# 既有因影響評分／機率／歷史帳／forward／或受介面所限而列於 docs/plans/2026-12-26-k221-hkcomp.md 嘅檔案；
# 唔准再新增任何重複實作。
ALLOWED_LEGACY_RESULTS_GLOB_FILES = {
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_benter_place.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_benter_stage2.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_exotic_shadow.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py",
    ".agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_purton_rival.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_eval_harness.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_history_foreign_identity.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_rail_bias_ledger.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_results_db.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/pit_backtest.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/rescore_backtest.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/review_auto_weighting.py",
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/walk_forward_auto_backtest.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_reverse_bias_shadow.py",
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_shadow_monitor.py",
}

ALLOWED_SEASON_FOLDER_FORMAT_FILES = {
    ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/overlays.py",   # 只係讀晒所有馬季（glob），冇自己分桶
    ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_results_db.py",
    ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts/crawl_hkjc_jockey_trainer.py",
}


def _has_results_glob_call(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = node.func.attr if isinstance(node.func, ast.Attribute) else (
            node.func.id if isinstance(node.func, ast.Name) else ""
        )
        if func_name not in {"glob", "rglob", "_safe_rglob"}:
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and "全日賽果.json" in arg.value:
                return True
    return False


def _has_season_folder_fstring(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = [
                v.value for v in node.values
                if isinstance(v, ast.Constant) and isinstance(v.value, str)
            ]
            if any("hkjc results " in part for part in parts):
                return True
    return False


def test_ast_guard_blocks_duplicate_results_glob_and_season_folder_bucketing() -> None:
    hkjc_root = REPO / ".agents" / "skills" / "hkjc_racing"
    skip_parts = {"tests", "scratch", "archive", "__pycache__"}

    for rel in sorted(ALLOWED_LEGACY_RESULTS_GLOB_FILES | ALLOWED_SEASON_FOLDER_FORMAT_FILES):
        assert (REPO / rel).is_file(), f"allowlist 檔案唔存在：{rel}"

    found_glob_files: set[str] = set()
    found_season_format_files: set[str] = set()

    for path in sorted(hkjc_root.rglob("*.py")):
        rel = path.relative_to(REPO)
        if skip_parts & set(rel.parts) or rel.name.startswith("test_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel_str = rel.as_posix()
        if _has_results_glob_call(tree):
            found_glob_files.add(rel_str)
        if _has_season_folder_fstring(tree):
            found_season_format_files.add(rel_str)

    assert sorted(found_glob_files - ALLOWED_LEGACY_RESULTS_GLOB_FILES) == [], (
        "唔准再另寫 *全日賽果.json 定位，請改為 import hkjc_results_db.find_meeting_results_file"
    )
    assert sorted(found_season_format_files - ALLOWED_SEASON_FOLDER_FORMAT_FILES) == [], (
        "唔准再另寫 hkjc results 馬季分桶，請改為 import hkjc_results_db.season_folder_name"
    )

    # 明確核對今批搬遷嘅兩個檔案已經唔再有重複實作，而且有從 hkjc_results_db 匯入唯一真源
    sync_tree = ast.parse((SCRIPTS / "sync_hkjc_results_database.py").read_text(encoding="utf-8"))
    sync_imports = {
        alias.name
        for node in ast.walk(sync_tree)
        if isinstance(node, ast.ImportFrom) and node.module == "hkjc_results_db"
        for alias in node.names
    }
    assert "season_folder_name" in sync_imports
    assert not any(
        isinstance(node, ast.FunctionDef) and node.name == "infer_season_bucket"
        for node in ast.walk(sync_tree)
    )

    anomaly_tree = ast.parse((SCRIPTS / "hkjc_build_anomaly_annotations.py").read_text(encoding="utf-8"))
    anomaly_imports = {
        alias.name
        for node in ast.walk(anomaly_tree)
        if isinstance(node, ast.ImportFrom) and node.module == "hkjc_results_db"
        for alias in node.names
    }
    assert "find_meeting_results_file" in anomaly_imports
    assert not _has_results_glob_call(anomaly_tree)
