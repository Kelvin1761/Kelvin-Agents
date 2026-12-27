"""AU evening split (19:00 evening-analyse + 22:30 evening) & reboot protection tests."""
from __future__ import annotations

import re
import inspect
import contextlib
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace


def test_evening_race_pages_refresh_while_morning_uses_cache(tmp_path, monkeypatch):
    import sb_browser_fetch

    cached = tmp_path / "cached"
    cached.write_text("old")
    monkeypatch.setattr(sb_browser_fetch, "cache_path", lambda _url: cached)
    calls = []
    monkeypatch.setattr(S, "fetch_page", lambda _log, url, **kwargs: calls.append((url, kwargs)) or "new")
    evening = SimpleNamespace(data={"mode": "evening"}, site_refusing=False)
    morning = SimpleNamespace(data={"mode": "morning"}, site_refusing=False)
    assert S.warm_race_pages(evening, "meeting", ["1"], "test") == ["1"]
    assert calls[0][1]["force"] is True
    calls.clear()
    assert S.warm_race_pages(morning, "meeting", ["1"], "test") == ["1"]
    assert calls == []


def test_timed_records_seconds_and_never_breaks_the_run(monkeypatch):
    lines = []
    monkeypatch.setattr(S, "log", lines.append)
    ticks = iter([100.0, 102.5, 200.0, 201.0])
    monkeypatch.setattr(S.time, "monotonic", lambda: next(ticks))
    runlog = SimpleNamespace(data={}, flush=lambda: None)
    with S._timed(runlog, "2026-12-28 Randwick", "people"):
        pass
    with pytest.raises(ValueError):       # 步驟本身嘅錯照拋，唔俾計時食咗
        with S._timed(runlog, "2026-12-28 Randwick", "total", emit=True):
            raise ValueError("step failed")
    assert runlog.data["meeting_timings"] == {"2026-12-28 Randwick": {"people": 2.5, "total": 1.0}}
    assert lines == ["[timing] 2026-12-28 Randwick people=2.5s total=1.0s"]
    # 計時本身壞咗（冇 data、flush 爆）都唔可以影響 run。
    monkeypatch.setattr(S.time, "monotonic", lambda: 0.0)
    with S._timed(SimpleNamespace(), "x", "total", emit=True):
        pass
    def boom():
        raise OSError("disk full")
    with S._timed(SimpleNamespace(data={}, flush=boom), "x", "total", emit=True):
        pass
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

HERE = Path(__file__).resolve().parent
AU_AUTO = HERE.parent
REPO_ROOT = Path(__file__).resolve().parents[5]
SCRIPTS_DIR = REPO_ROOT / ".agents" / "scripts"
SHARED_DIR = REPO_ROOT / ".agents" / "skills"

for _p in (str(AU_AUTO), str(SCRIPTS_DIR), str(SHARED_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import au_daily_schedule as S  # noqa: E402
import au_healthcheck as H  # noqa: E402
import au_notify  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
MEETING_NAME = "2026-12-22 Randwick Race 1-2"


@pytest.fixture(autouse=True)
def _isolate_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "sched_logs"))


def _args(**overrides) -> SimpleNamespace:
    base = dict(
        skip_review=False,
        skip_analysis=False,
        skip_results_ingest=False,
        skip_speed_shadow=False,
        skip_deploy=False,
        skip_refresh=False,
        no_archive=False,
        max_meetings=0,
        rounds=1,
        round_gap=0,
        ingest_from_date=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _make_complete_meeting(root: Path, name: str = MEETING_NAME, *, with_evidence: bool = True) -> tuple[Path, Path]:
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    files_manifest = []
    for rno in (1, 2):
        card_name = f"12-22 Race {rno} Racecard.md"
        logic_name = f"Race_{rno}_Logic.json"
        csv_name = f"Race_{rno}_Auto_Scoring.csv"
        md_name = f"Race_{rno}_Auto_Analysis.md"
        (folder / card_name).write_text("# card\n", encoding="utf-8")
        (folder / logic_name).write_text(json.dumps({"race": rno}), encoding="utf-8")
        (folder / csv_name).write_text("horse,score\nA,10\n", encoding="utf-8")
        (folder / md_name).write_text("# analysis\n", encoding="utf-8")
        for fname in (card_name, logic_name, csv_name, md_name):
            raw = (folder / fname).read_bytes()
            files_manifest.append({
                "name": fname,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
            })
    snap = folder / "_prediction_snapshots" / "snap-1"
    if with_evidence:
        snap.mkdir(parents=True, exist_ok=True)
        for entry in files_manifest:
            (snap / entry["name"]).write_bytes((folder / entry["name"]).read_bytes())
        manifest = {
            "schema_version": "wong-choi-prediction-snapshot/v1",
            "domain": "au",
            "event_id": name,
            "created_at": "2026-12-21T08:15:00+00:00",
            "recommendations": [],
            "files": files_manifest,
        }
        (snap / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return folder, snap


def _build_shadow_receipt(meeting_name: str, snap_path: Path | None, prediction_id: str = "pred-1") -> list[dict]:
    if snap_path is None or not (snap_path / "manifest.json").is_file():
        return []
    manifest_raw = (snap_path / "manifest.json").read_bytes()
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    manifest = json.loads(manifest_raw.decode("utf-8"))
    by_name = {row["name"]: row["sha256"] for row in manifest.get("files") or [] if isinstance(row, dict)}
    races = []
    for rno in (1, 2):
        names = [f"Race_{rno}_{s}" for s in ("Logic.json", "Auto_Analysis.md", "Auto_Scoring.csv")]
        if all(n in by_name for n in names):
            races.append({
                "race": rno,
                "prediction_id": prediction_id,
                "manifest_sha256": manifest_sha,
                "input_hashes": {n: by_name[n] for n in names},
                "expected_id": None,
                "start_at": f"2026-12-22T0{rno}:00:00+00:00",
            })
    if not races:
        return []
    return [{
        "meeting": meeting_name,
        "snapshot": str(snap_path),
        "evidence_dir": str(snap_path.parent.parent),
        "races": races,
    }]


def _write_evening_analyse_log(
    log_dir: Path,
    *,
    day: str = "2026-12-21",
    status: str = "ok",
    planned: int = 1,
    analysed: int = 1,
    pending: int = 0,
    meeting_name: str = MEETING_NAME,
    snap_path: Path | None = None,
    ev_status: str = "ok",
    started_at: str = "2026-12-21T19:00:00+11:00",
    completed_at: str | None = "2026-12-21T19:20:00+11:00",
    filename: str = "run-evening-analyse-20261221T190000.json",
    prediction_id: str = "pred-1",
    include_shadow_receipt: bool = True,
    extra: dict | None = None,
) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "task_name": "au-wong-choi-evening-analyse",
        "mode": "evening-analyse",
        "review_day": day,
        "status": status,
        "started_at": started_at,
        "completed_at": completed_at,
        "evening_analyse_meetings": [meeting_name],
        "races_added": [{"meeting": meeting_name, "races": [1, 2], "complete": True}],
        "au_shadow_receipts": (
            _build_shadow_receipt(meeting_name, snap_path, prediction_id)
            if include_shadow_receipt
            else []
        ),
        "steps": [
            {
                "step": "analyse-next-day",
                "status": "done",
                "planned": planned,
                "analysed": analysed,
                "pending": pending,
            },
            {
                "step": "prediction-evidence",
                "status": ev_status,
                "meetings": [
                    {
                        "meeting": meeting_name,
                        "snapshot": str(snap_path) if snap_path is not None else "",
                        "status": "appended",
                        "prediction_id": prediction_id,
                    }
                ],
            },
        ],
        "meetings_processed": [],
        "errors": [],
        "warnings": [],
    }
    if extra:
        payload.update(extra)
    out = log_dir / filename
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return out


# ── 1. Mode dispatch ────────────────────────────────────────────────────────

def test_evening_analyse_only_runs_analysis_and_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, _ = _make_complete_meeting(tmp_path)
    runlog = S.RunLog("evening-analyse", date(2026, 12, 21), tmp_path / "run.json", notify=False)
    forbidden = (
        "step_review_archive",
        "push_reflection",
        "step_settlement_evidence",
        "step_ingest_results",
        "step_exotic_settlement",
        "step_trainer_residual_table",
        "step_trainer_residual_shadow",
        "step_speed_shadow",
        "step_post_review",
        "step_benter_stage2",
        "step_forward_tracker",
        "step_dashboard",
        "step_mirror_reports",
        "push_run_summary",
        "push_betting",
    )
    guards = {name: mock.Mock(side_effect=AssertionError(f"{name} must not run")) for name in forbidden}
    for name, fn in guards.items():
        monkeypatch.setattr(S, name, fn)
    monkeypatch.setattr(S, "step_analyse_next_day", mock.Mock(return_value=[folder]))
    monkeypatch.setattr(S, "step_prediction_evidence", mock.Mock(return_value=True))
    monkeypatch.setattr(S, "close_browser", mock.Mock())
    monkeypatch.setattr(S, "finish_run", mock.Mock(return_value=S.EXIT_OK))

    assert S.run_evening_analyse(runlog, _args(), date(2026, 12, 21)) == S.EXIT_OK
    S.step_analyse_next_day.assert_called_once()
    S.step_prediction_evidence.assert_called_once_with(runlog, [folder])
    assert runlog.data["evening_analyse_meetings"] == [MEETING_NAME]
    assert runlog.data["cloudflare_deployment"] is None
    for name, fn in guards.items():
        fn.assert_not_called(), f"{name} was called"


def test_evening_analyse_notify_label_and_no_deploy_text() -> None:
    title, body = au_notify.summarise(
        {"mode": "evening-analyse", "status": "ok", "review_day": "2026-12-21", "duration_seconds": 600}
    )
    assert "晚更分析" in title
    assert "22:30" in body


def test_main_dispatches_evening_analyse_and_evening_waits_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(S, "LOG_DIR", tmp_path)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.delenv("WC_AU_LOCK_WAIT_SECONDS", raising=False)
    lock = mock.Mock(side_effect=lambda **kw: contextlib.nullcontext(False))
    monkeypatch.setattr(S, "single_run_lock", lock)
    assert S.main(["--mode", "evening", "--no-notify"]) == S.EXIT_TEMPORARY
    lock.assert_called_with(wait_seconds=S.EVENING_LOCK_WAIT_SECONDS, poll_seconds=30)

    monkeypatch.setattr(S, "single_run_lock", lambda **kw: contextlib.nullcontext(True))
    monkeypatch.setattr(S, "check_data_root", lambda _rl: True)
    monkeypatch.setattr(S, "check_timezone", lambda _rl: None)
    ea = mock.Mock(return_value=S.EXIT_OK)
    monkeypatch.setattr(S, "run_evening_analyse", ea)
    assert S.main(["--mode", "evening-analyse", "--today", "2026-12-21", "--no-notify"]) == S.EXIT_OK
    ea.assert_called_once()


def test_main_sigterm_marks_runlog_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(S, "LOG_DIR", tmp_path)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "single_run_lock", lambda **kw: contextlib.nullcontext(True))
    monkeypatch.setattr(S, "check_data_root", lambda _rl: True)
    monkeypatch.setattr(S, "check_timezone", lambda _rl: None)
    monkeypatch.setattr(S, "close_browser", mock.Mock())

    def _kill_self(_rl, _args, _day):
        os.kill(os.getpid(), signal.SIGTERM)
        return S.EXIT_OK

    monkeypatch.setattr(S, "run_evening_analyse", _kill_self)
    rc = S.main(["--mode", "evening-analyse", "--today", "2026-12-21", "--no-notify"])
    assert rc == 128 + signal.SIGTERM
    logs = list(tmp_path.glob("run-evening-analyse-*.json"))
    assert len(logs) == 1
    data = json.loads(logs[0].read_text(encoding="utf-8"))
    assert data["status"] == "interrupted"
    assert data["interrupted_signal"] == "SIGTERM"


# ── 2. 22:30 full analysis (no 19:00 reuse) ─────────────────────────────────

def _patch_evening_pre_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "step_review_archive",
        "push_reflection",
        "step_settlement_evidence",
        "step_ingest_results",
        "step_exotic_settlement",
        "step_trainer_residual_table",
        "step_trainer_residual_shadow",
        "step_mirror_reports",
        "push_run_summary",
        "push_betting",
        "close_browser",
    ):
        ret = [] if name == "step_review_archive" else True
        monkeypatch.setattr(S, name, mock.Mock(return_value=ret))


def test_evening_never_reuses_1900_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_dir = tmp_path / "logs"
    au_root = tmp_path / "AU"
    arch_root = au_root / "Archive"
    folder, snap = _make_complete_meeting(au_root)
    _write_evening_analyse_log(log_dir, snap_path=snap)
    monkeypatch.setattr(S, "LOG_DIR", log_dir)
    monkeypatch.setattr(S, "AU_RACING", au_root)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", arch_root)
    monkeypatch.setenv("WC_AU_PROGRESSIVE_PUBLISH", "0")
    _patch_evening_pre_steps(monkeypatch)

    assert not hasattr(S, "find_reusable_evening_analyse")
    assert not hasattr(S, "_validate_evening_reuse_live")
    assert not hasattr(S, "_restore_reused_shadow_receipts")

    analyse = mock.Mock(return_value=[folder])
    monkeypatch.setattr(S, "step_analyse_next_day", analyse)
    evidence = mock.Mock(return_value=True)
    monkeypatch.setattr(S, "step_prediction_evidence", evidence)
    dashboard = mock.Mock(return_value=True)
    monkeypatch.setattr(S, "step_dashboard", dashboard)
    monkeypatch.setattr(S, "_card_delivery", mock.Mock(return_value=(True, True)))
    monkeypatch.setattr(S, "finish_run", mock.Mock(return_value=S.EXIT_OK))

    # Even if 19:00 logs exist, 22:30 must not read them to decide anything.
    orig_read_text = Path.read_text

    def _forbid_1900_log_read(self: Path, *args, **kwargs):
        if "run-evening-analyse-" in self.name:
            raise AssertionError(f"22:30 must not read 19:00 log: {self}")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _forbid_1900_log_read)

    runlog = S.RunLog("evening", date(2026, 12, 21), tmp_path / "evening.json", notify=False)
    assert S.run_evening(runlog, _args(skip_speed_shadow=True), date(2026, 12, 21)) == S.EXIT_OK

    analyse.assert_called_once()
    assert analyse.call_args.kwargs["force_reanalyse"] is True
    assert analyse.call_args.kwargs["force_index"] is True
    evidence.assert_called_once_with(runlog, [folder])
    dashboard.assert_called_once()
    assert dashboard.call_args.kwargs["recover_unpublished"] is False
    assert dashboard.call_args.kwargs["isolate_failures"] is True
    assert not any(s["step"] == "evening-analyse-reuse" for s in runlog.data["steps"])
    assert not any(s["step"] == "prediction-evidence" and s["status"] == "reused" for s in runlog.data["steps"])
    assert not runlog.data.get("au_shadow_receipts")


def test_fetch_date_index_forwards_force_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def _fake_fetch_page(_rl, url, *, force: bool = False, where: str = ""):
        calls.append({"url": url, "force": force, "where": where})
        return "<html></html>"

    monkeypatch.setattr(S, "fetch_page", _fake_fetch_page)
    monkeypatch.setattr("claw_sportsbet_form.parse_date_index", lambda _html: {})
    runlog = mock.Mock()
    assert S.fetch_date_index(runlog, "2026-12-22", force=True) == {}
    assert calls[0]["force"] is True


def test_evening_excludes_1900_meeting_dropped_from_2230_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import au_betting
    import wongchoi_paths

    au_root = tmp_path / "AU"
    arch_root = au_root / "Archive"
    folder_a, _ = _make_complete_meeting(au_root, name="2026-12-22 Randwick Race 1-2", with_evidence=False)
    folder_b, _ = _make_complete_meeting(au_root, name="2026-12-22 Flemington Race 1-2", with_evidence=False)
    monkeypatch.setattr(S, "AU_RACING", au_root)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", arch_root)
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", au_root)
    monkeypatch.setattr(S, "record_race_start_times", lambda *_a, **_kw: False)
    monkeypatch.setattr(S, "alert_now", lambda *_a, **_kw: False)
    monkeypatch.setattr(
        S,
        "find_meeting_dir",
        lambda _day, venue: folder_a if "randwick" in venue.lower() else folder_b,
    )

    discover_calls: list[dict] = []

    def _fake_discover(_rl, _review_day, *, target_day=None, force_index=False):
        discover_calls.append({"target_day": target_day, "force_index": force_index})
        return {
            "target": "2026-12-22",
            "by_day": {},
            "planned": [
                {"slug": "randwick", "venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4"},
            ],
            "first_starts": {},
            "race_starts": {},
        }

    monkeypatch.setattr(S, "_discover_target_day_plan", _fake_discover)

    def _fake_analyse_one(runlog, _day, plan, *, force_reanalyse=False):
        assert force_reanalyse is True
        assert plan["venue"] == "Randwick"
        runlog.meeting(folder_a.name, "analysed", races=[1, 2], expected=2)
        runlog.data["races_added"].append({"meeting": folder_a.name, "races": [1, 2], "complete": True})
        return folder_a, True, True

    monkeypatch.setattr(S, "analyse_one_meeting", _fake_analyse_one)
    runlog = S.RunLog("evening", date(2026, 12, 21), tmp_path / "run.json", notify=False)
    analysed = S.step_analyse_next_day(
        runlog, date(2026, 12, 21), rounds=1, round_gap=0, force_reanalyse=True, force_index=True
    )

    assert discover_calls == [{"target_day": None, "force_index": True}]
    assert analysed == [folder_a]
    assert not (folder_a / S.ANALYSIS_PENDING).exists()
    assert (folder_b / S.ANALYSIS_PENDING).is_file()
    assert folder_b.name in runlog.data.get("unplanned_excluded_meetings", [])
    assert S.unpublished_local_meetings({"meetings": []}, [], date(2026, 12, 21)) == [folder_a]
    assert au_betting._folders("2026-12-22") == [folder_a]

    # push_betting also explicitly passes dropped meeting in exclude_meetings.
    seen_exclude: list[set[str]] = []
    monkeypatch.setattr(au_betting, "bet_list", lambda _d, _w="first", exclude_meetings=None: (
        seen_exclude.append(set(exclude_meetings or ())) or None
    ))
    runlog.notify_enabled = True
    S.push_betting(runlog, "2026-12-22", "list")
    assert seen_exclude and folder_b.name in seen_exclude[0]


def test_bet_list_excludes_pending_dropped_meeting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import au_betting
    import wongchoi_paths

    au_root = tmp_path / "AU"
    folder_a, _ = _make_complete_meeting(au_root, name="2026-12-22 Randwick Race 1-2", with_evidence=False)
    folder_b, _ = _make_complete_meeting(au_root, name="2026-12-22 Flemington Race 1-2", with_evidence=False)
    (folder_b / S.ANALYSIS_PENDING).write_text("Not in 2026-12-22 live plan\n", encoding="utf-8")
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", au_root)
    monkeypatch.setattr(
        au_betting,
        "meeting_bets",
        lambda folder, _which: (
            [{"race": 1, "picks": [(1, "Horse", 3.0)], "bets": [(1, "Horse", 3.0)], "watch": []}],
            ["2026-12-21 22:35"],
            ["evening"],
        ),
    )
    text = au_betting.bet_list("2026-12-22", "first")
    assert text is not None
    assert "Randwick" in text
    assert "Flemington" not in text
    assert au_betting._folders("2026-12-22") == [folder_a]


def test_full_reanalyse_failure_marks_pending_partial_and_skips_betting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import au_betting

    au_root = tmp_path / "AU"
    arch_root = au_root / "Archive"
    folder_ok, _ = _make_complete_meeting(au_root, name="2026-12-22 Randwick Race 1-2", with_evidence=False)
    folder_fail, _ = _make_complete_meeting(au_root, name="2026-12-22 Flemington Race 1-2", with_evidence=False)
    monkeypatch.setattr(S, "AU_RACING", au_root)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", arch_root)
    monkeypatch.setattr(S, "record_race_start_times", lambda *_a, **_kw: False)
    monkeypatch.setattr(S, "alert_now", lambda *_a, **_kw: False)
    monkeypatch.setattr(
        S,
        "find_meeting_dir",
        lambda _day, venue: folder_ok if "randwick" in venue.lower() else folder_fail,
    )
    monkeypatch.setattr(
        S,
        "_discover_target_day_plan",
        lambda *_a, **_kw: {
            "target": "2026-12-22",
            "by_day": {},
            "planned": [
                {"slug": "randwick", "venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4"},
                {"slug": "flemington", "venue": "Flemington", "meetingId": "m-2", "races": ["r1", "r2"], "going": "Good 4"},
            ],
            "first_starts": {},
            "race_starts": {},
        },
    )

    def _fake_analyse_one(runlog, _day, plan, *, force_reanalyse=False):
        assert force_reanalyse is True
        if plan["venue"] == "Flemington":
            raise S.TemporaryFailure("boom")
        runlog.meeting(folder_ok.name, "analysed", races=[1, 2], expected=2)
        runlog.data["races_added"].append({"meeting": folder_ok.name, "races": [1, 2], "complete": True})
        return folder_ok, True, True

    monkeypatch.setattr(S, "analyse_one_meeting", _fake_analyse_one)
    runlog = S.RunLog("evening", date(2026, 12, 21), tmp_path / "run.json", notify=False)
    analysed = S.step_analyse_next_day(runlog, date(2026, 12, 21), rounds=1, round_gap=0, force_reanalyse=True)
    assert analysed == [folder_ok]
    assert not (folder_ok / S.ANALYSIS_PENDING).exists()
    assert (folder_fail / S.ANALYSIS_PENDING).is_file()
    assert ("2026-12-22", "flemington") in S._failed_meeting_keys(runlog)

    # Even without invoking push_betting, au_betting skips the pending folder.
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", au_root)
    assert au_betting._folders("2026-12-22") == [folder_ok]

    # push_betting passes exclude_meetings for any failed meeting identity.
    seen_exclude: list[set[str]] = []
    monkeypatch.setattr(au_betting, "bet_list", lambda _d, _w="first", exclude_meetings=None: (
        seen_exclude.append(set(exclude_meetings or ())) or None
    ))
    runlog.notify_enabled = True
    S.push_betting(runlog, "2026-12-22", "list")
    assert seen_exclude and any("Flemington" in name for name in seen_exclude[0])


@pytest.mark.parametrize("partial", [False, True])
def test_telegram_retry_quarantines_when_refresh_fails(tmp_path, monkeypatch, partial):
    folder, _ = _make_complete_meeting(tmp_path, with_evidence=False)
    if partial:
        next(folder.glob("Race_*_Auto_Analysis.md")).unlink()
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", tmp_path / "Archive")
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    monkeypatch.setattr(S, "record_race_start_times", lambda *_a, **_k: False)
    monkeypatch.setattr(S, "step_model_blend", lambda *_: None)
    quarantine = mock.Mock()
    monkeypatch.setattr(S, "_quarantine_unplanned_meetings", quarantine)
    monkeypatch.setattr(S, "alert_now", lambda *_a, **_k: None)
    monkeypatch.setattr(S, "warm_race_pages", mock.Mock(side_effect=S.TemporaryFailure("offline")))
    monkeypatch.setattr(S, "_discover_target_day_plan", lambda *_a, **_k: {
        "target": "2026-12-22", "planned": [{"venue": "Randwick", "meetingId": "m", "races": ["r1", "r2"]}],
        "first_starts": {}, "race_starts": {},
    })
    _patch_evening_pre_steps(monkeypatch)
    for name in ("step_au_tabicl_paper_health", "step_exotic_settlement", "step_refund_pick_settlement",
                 "step_trainer_residual_table", "step_trainer_residual_shadow", "step_prediction_evidence",
                 "step_dashboard", "_seal_evening_paper"):
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))
    monkeypatch.setattr(S, "_card_delivery", lambda *_a, **_k: (False, True))
    log = S.RunLog("evening", date(2026, 12, 21), tmp_path / "run.json", notify=False)
    S._evening_card(log, _args(skip_review=True, skip_results_ingest=True, skip_speed_shadow=True,
                               skip_deploy=True, retry_incomplete=True), date(2026, 12, 21))
    assert (folder / S.ANALYSIS_PENDING).exists()
    S.warm_race_pages.assert_called_once()
    quarantine.assert_called_once()


def test_analyse_one_meeting_force_reanalyse_does_not_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, _ = _make_complete_meeting(tmp_path)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", tmp_path / "Archive")
    monkeypatch.setattr(S, "find_meeting_dir", lambda _day, _venue: folder)
    runlog = S.RunLog("evening", date(2026, 12, 21), tmp_path / "run.json", notify=False)
    plan = {"venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4"}

    res_folder, complete, gained = S.analyse_one_meeting(runlog, "2026-12-22", plan)
    assert res_folder == folder and complete is True and gained is False
    assert any(m["status"] == "skipped_already_analysed" for m in runlog.data["meetings_processed"])

    warm_called = mock.Mock(side_effect=S.TemporaryFailure("reached re-extraction"))
    monkeypatch.setattr(S, "warm_race_pages", warm_called)
    with pytest.raises(S.TemporaryFailure, match="reached re-extraction"):
        S.analyse_one_meeting(runlog, "2026-12-22", plan, force_reanalyse=True)
    warm_called.assert_called_once()


# ── 3. Killed-run recovery ──────────────────────────────────────────────────

def test_killed_run_classification_and_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert S.is_killed_run({"mode": "evening", "status": "running", "started_at": "2026-12-20T22:00:00+11:00", "completed_at": None})
    assert S.is_killed_run({"mode": "evening-analyse", "status": "interrupted", "started_at": "2026-12-21T19:00:00+11:00"})
    assert S.is_killed_run({"mode": "evening", "status": "failed", "interrupted_signal": "SIGTERM"})
    assert not S.is_killed_run({"mode": "evening", "status": "ok", "started_at": "2026-12-20T22:00:00+11:00", "completed_at": "2026-12-20T23:00:00+11:00"})
    assert not S.is_killed_run({"mode": "morning", "status": "running", "started_at": "2026-12-20T10:00:00+11:00", "completed_at": None})

    assert S.in_evening_recovery_window("evening-analyse", "2026-12-21T19:00:00+11:00", datetime(2026, 12, 21, 22, 14, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening-analyse", "2026-12-21T19:00:00+11:00", datetime(2026, 12, 21, 22, 15, tzinfo=SYDNEY))
    assert S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 20, 22, 30, tzinfo=SYDNEY))
    assert S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 21, 1, 30, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 21, 2, 0, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 21, 2, 30, tzinfo=SYDNEY))

    # Post-midnight kill (00:10) must NOT be allowed to rerun at 09:15 (morning - 45 min).
    assert S.in_evening_recovery_window("evening", "2026-12-22T00:10:00+11:00", datetime(2026, 12, 22, 1, 0, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening", "2026-12-22T00:10:00+11:00", datetime(2026, 12, 22, 2, 0, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening", "2026-12-22T00:10:00+11:00", datetime(2026, 12, 22, 9, 15, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window(
        "evening",
        "2026-12-22T00:10:00+11:00",
        datetime(2026, 12, 22, 9, 15, tzinfo=SYDNEY),
        review_day="2026-12-21",
    )
    # Morning blackout (within 60 min before morning schedule) enforced in Australia/Sydney.
    monkeypatch.setattr(S, "_au_morning_schedule_time", lambda: (2, 15))
    assert S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 21, 1, 14, tzinfo=SYDNEY))
    assert not S.in_evening_recovery_window("evening", "2026-12-20T22:00:00+11:00", datetime(2026, 12, 21, 1, 15, tzinfo=SYDNEY))
    monkeypatch.setattr(S, "_au_morning_schedule_time", lambda: (10, 0))

    # Killed run at 00:10 -> classify at 09:15 must alert, never rerun.
    midnight_log = tmp_path / "run-evening-20261222T001000.json"
    midnight_log.write_text(
        json.dumps({
            "mode": "evening",
            "review_day": "2026-12-21",
            "status": "running",
            "started_at": "2026-12-22T00:10:00+11:00",
            "completed_at": None,
        }),
        encoding="utf-8",
    )
    assert S.classify_killed_evening_recovery(datetime(2026, 12, 22, 9, 15, tzinfo=SYDNEY), log_dir=tmp_path)["action"] == "alert"
    midnight_log.unlink()

    # Killed run superseded by later ok run must not trigger recovery.
    _write_evening_analyse_log(
        tmp_path, status="running", completed_at=None,
        started_at="2026-12-21T19:00:00+11:00",
        filename="run-evening-analyse-20261221T190000.json",
    )
    assert S.classify_killed_evening_recovery(datetime(2026, 12, 21, 19, 30, tzinfo=SYDNEY), log_dir=tmp_path)["action"] == "rerun"
    assert S.classify_killed_evening_recovery(datetime(2026, 12, 21, 22, 25, tzinfo=SYDNEY), log_dir=tmp_path)["action"] == "alert"
    _write_evening_analyse_log(
        tmp_path, status="ok",
        started_at="2026-12-21T19:40:00+11:00",
        filename="run-evening-analyse-20261221T194000.json",
    )
    assert S.classify_killed_evening_recovery(datetime(2026, 12, 21, 20, 0, tzinfo=SYDNEY), log_dir=tmp_path) is None


def test_killed_run_older_than_two_days_is_ignored(tmp_path: Path) -> None:
    """2026-12-22：boot-recovery 一裝好就報咗兩個月前嘅被殺紀錄；舊帳唔准逐單報。"""
    for day in ("20261022", "20261220"):
        iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        (tmp_path / f"run-evening-{day}T220000.json").write_text(json.dumps({
            "mode": "evening", "review_day": iso, "status": "running",
            "started_at": f"{iso}T22:00:00+11:00", "completed_at": None,
        }), encoding="utf-8")
    now = datetime(2026, 12, 22, 9, 15, tzinfo=SYDNEY)
    recent = S.classify_killed_evening_recovery(now, log_dir=tmp_path)
    assert recent["path"].name == "run-evening-20261220T220000.json" and recent["action"] == "alert"
    assert S.classify_killed_evening_recovery(now, log_dir=tmp_path, attempted={recent["path"].name}) is None


def test_healthcheck_recover_killed_evening_rerun_and_alert_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wongchoi_paths

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    runner = tmp_path / "run_au_daily_schedule.sh"
    runner.write_text("#!/bin/sh\n", encoding="utf-8")
    attempted_file = tmp_path / "autofix_attempted.json"
    monkeypatch.setattr(H, "ATTEMPTED", attempted_file)
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)

    (log_dir / "run-evening-20261220T220000.json").write_text(
        json.dumps({
            "mode": "evening",
            "review_day": "2026-12-20",
            "status": "running",
            "started_at": "2026-12-20T22:00:00+11:00",
            "completed_at": None,
        }),
        encoding="utf-8",
    )
    popen = mock.Mock()
    res = H.recover_killed_evening(
        now=datetime(2026, 12, 20, 22, 30, tzinfo=SYDNEY),
        log_dir=log_dir,
        runner=runner,
        popen=popen,
    )
    assert res is not None and res[0] == "rerun"
    popen.assert_called_once()
    cmd = popen.call_args.args[0]
    assert cmd[:3] == [str(runner), "evening", "--slot"]
    # Second call sees _mark and does not fire again.
    assert H.recover_killed_evening(
        now=datetime(2026, 12, 20, 22, 35, tzinfo=SYDNEY),
        log_dir=log_dir,
        runner=runner,
        popen=popen,
    ) is None

    # Past window -> alert without spawning subprocess.
    attempted_file.unlink()
    popen.reset_mock()
    res2 = H.recover_killed_evening(
        now=datetime(2026, 12, 21, 2, 30, tzinfo=SYDNEY),
        log_dir=log_dir,
        runner=runner,
        popen=popen,
    )
    assert res2 is not None and res2[0] == "alert"
    popen.assert_not_called()


def test_healthcheck_recover_killed_evening_holds_lock_during_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wongchoi_paths

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    runner = tmp_path / "run_au_daily_schedule.sh"
    runner.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(H, "ATTEMPTED", tmp_path / "autofix_attempted.json")
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    lock_path = tmp_path / ".au_daily_schedule.lock"

    # 1. While another process holds the scheduler lock, recover must not scan logs.
    classify = mock.Mock(side_effect=AssertionError("must not scan while lock is held"))
    monkeypatch.setattr(S, "classify_killed_evening_recovery", classify)
    with lock_path.open("a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert H.recover_killed_evening(
                now=datetime(2026, 12, 20, 22, 30, tzinfo=SYDNEY),
                log_dir=log_dir,
                runner=runner,
                popen=mock.Mock(),
            ) is None
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
    classify.assert_not_called()

    # 2. When unlocked, lock is held during BOTH scan AND popen spawn,
    #    and the spawned recovery process receives a bounded lock wait.
    observed = {}

    def _can_lock() -> bool:
        with lock_path.open("a+") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(probe, fcntl.LOCK_UN)
            return True

    def _fake_classify(_now, *, log_dir, attempted):
        observed["can_lock_during_scan"] = _can_lock()
        return {
            "path": log_dir / "run-evening-20261220T220000.json",
            "run": {},
            "mode": "evening",
            "review_day": "2026-12-20",
            "started_at": "2026-12-20T22:00:00+11:00",
            "reason": "no_finish",
            "action": "rerun",
        }

    def _fake_popen(*_args, **kwargs):
        observed["can_lock_during_popen"] = _can_lock()
        observed["env"] = kwargs.get("env") or {}

    monkeypatch.setattr(S, "classify_killed_evening_recovery", _fake_classify)
    res = H.recover_killed_evening(
        now=datetime(2026, 12, 20, 22, 30, tzinfo=SYDNEY),
        log_dir=log_dir,
        runner=runner,
        popen=_fake_popen,
    )
    assert res is not None and res[0] == "rerun"
    assert observed["can_lock_during_scan"] is False
    assert observed["can_lock_during_popen"] is False
    assert int(observed["env"]["WC_AU_LOCK_WAIT_SECONDS"]) == S.EVENING_LOCK_WAIT_SECONDS


def test_healthcheck_does_not_mark_new_run_after_decision_time_as_dead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wongchoi_paths

    decision_at = datetime(2026, 12, 21, 22, 30, 0, tzinfo=SYDNEY)
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(H, "HERE", tmp_path)
    monkeypatch.setattr(H, "ATTEMPTED", tmp_path / "autofix_attempted.json")
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)

    # New run started after decision_at (both started_at and filename > decision_at).
    newer = logs / "run-evening-20261221T223005.json"
    newer.write_text(
        json.dumps({
            "mode": "evening",
            "review_day": "2026-12-21",
            "status": "running",
            "started_at": "2026-12-21T22:30:05+11:00",
            "completed_at": None,
        }),
        encoding="utf-8",
    )
    assert S.find_killed_evening_run(decision_at, log_dir=logs) is None
    assert H.last_failed_run(not_after=decision_at) is None
    assert H.autofix_last_failure(not_after=decision_at) is None

    # Filename alone > decision_at also excludes the run from being marked dead.
    newer.unlink()
    fname_newer = logs / "run-evening-20261221T223009.json"
    fname_newer.write_text(
        json.dumps({
            "mode": "evening",
            "review_day": "2026-12-21",
            "status": "running",
            "completed_at": None,
        }),
        encoding="utf-8",
    )
    assert S.find_killed_evening_run(decision_at, log_dir=logs) is None
    assert H.last_failed_run(not_after=decision_at) is None

    # While scheduler lock is held, autofix_last_failure must not scan or report.
    lock_path = tmp_path / ".au_daily_schedule.lock"
    last_fn = mock.Mock(side_effect=AssertionError("must not scan while lock is held"))
    monkeypatch.setattr(H, "last_failed_run", last_fn)
    with lock_path.open("a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert H.autofix_last_failure(not_after=decision_at) is None
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
    last_fn.assert_not_called()


def test_healthcheck_recover_killed_evening_only_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = ("check", "weekly_field_health_digest", "autofix_last_failure", "start_analysis_recovery", "heal")
    guards = {name: mock.Mock(side_effect=AssertionError(f"{name} must not run")) for name in forbidden}
    for name, fn in guards.items():
        monkeypatch.setattr(H, name, fn)
    push = mock.Mock(return_value=["telegram: ok"])
    monkeypatch.setattr(au_notify, "push", push)

    monkeypatch.setattr(H, "recover_killed_evening", mock.Mock(return_value=None))
    assert H.main(["--recover-killed-evening-only"]) == 0
    push.assert_not_called()

    monkeypatch.setattr(H, "recover_killed_evening", mock.Mock(return_value=("rerun", "rerun msg")))
    assert H.main(["--recover-killed-evening-only"]) == 0
    push.assert_called_once_with("rerun msg")

    push.reset_mock()
    monkeypatch.setattr(H, "recover_killed_evening", mock.Mock(return_value=("alert", "alert msg")))
    assert H.main(["--recover-killed-evening-only"]) == 1
    push.assert_called_once_with("alert msg")

    for name, fn in guards.items():
        fn.assert_not_called(), f"{name} was called"


# ── 4. job_freshness REGISTRY ───────────────────────────────────────────────

def test_job_freshness_registers_evening_split() -> None:
    import job_freshness as jf
    from control_plane import Domain, FIXED_MODE_SLOTS

    assert "au-wong-choi.evening-analyse" in jf.REGISTRY
    assert "au-wong-choi.evening" in jf.REGISTRY
    analyse_globs, analyse_age = jf.REGISTRY["au-wong-choi.evening-analyse"]
    evening_globs, evening_age = jf.REGISTRY["au-wong-choi.evening"]
    assert jf._slot_glob("au", "evening-analyse", FIXED_MODE_SLOTS[(Domain.AU, "evening-analyse")]) in analyse_globs
    assert jf._slot_glob("au", "evening", FIXED_MODE_SLOTS[(Domain.AU, "evening")]) in evening_globs
    assert analyse_age > 0 and evening_age > 0


def test_boot_recovery_registered_everywhere() -> None:
    import job_freshness as jf
    from shared_wong_choi import runtime_launchd as rl

    full_label = "com.antigravity.au-wong-choi.boot-recovery"
    assert "au-wong-choi.boot-recovery" in jf.UNREGISTERED_REASON
    assert rl.DOMAIN_LABELS["au"][full_label] == (
        ".agents/skills/au_racing/au_daily_auto/run_au_auxiliary.sh",
    )
    prod_installer = (REPO_ROOT / ".agents/skills/central_wong_choi/install_production_runtime.sh").read_text(
        encoding="utf-8"
    )
    au_block = prod_installer.split("AU_LABELS=(", 1)[1].split(")", 1)[0]
    assert full_label in au_block
    au_installer = (AU_AUTO / "install_macos_launchd.sh").read_text(encoding="utf-8")
    labels_block = au_installer.split("LABELS=(", 1)[1].split(")", 1)[0]
    assert full_label in labels_block


# ── 5. ./重開前.sh smoke test ───────────────────────────────────────────────

def test_pre_reboot_script_smoke(tmp_path: Path) -> None:
    script = REPO_ROOT / "重開前.sh"
    assert script.is_file()
    help_res = subprocess.run(["bash", str(script), "--help"], capture_output=True, text=True, check=False)
    assert help_res.returncode == 0

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_ps = fake_bin / "ps"
    fake_ps.write_text("#!/bin/sh\ncat \"$FAKE_PS_FILE\"\n", encoding="utf-8")
    fake_ps.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}", "NO_COLOR": "1"}

    ps_clean = tmp_path / "clean.txt"
    ps_clean.write_text("  101 00:05 /usr/sbin/syslogd\n", encoding="utf-8")
    clean = subprocess.run(["bash", str(script)], env={**env, "FAKE_PS_FILE": str(ps_clean)}, capture_output=True, text=True)
    assert clean.returncode == 0
    assert "可以安心重開機" in clean.stdout

    ps_busy = tmp_path / "busy.txt"
    # macOS PIDs stop at 99998: a real shell can never be mistaken for these two
    # (2026-12-22: the script itself ran as PID 202 and skipped the row).
    ps_busy.write_text(
        "  900202 12:34 /usr/bin/python3 /repo/au_daily_schedule.py --mode evening-analyse\n"
        "  900303 00:20 /bin/bash ./保存.sh --path foo.py msg\n",
        encoding="utf-8",
    )
    busy = subprocess.run(["bash", str(script)], env={**env, "FAKE_PS_FILE": str(ps_busy)}, capture_output=True, text=True)
    assert busy.returncode == 1
    assert "暫時唔好重開機" in busy.stdout
    assert "AU 晚更分析" in busy.stdout
    assert "保存 / release" in busy.stdout


@pytest.mark.parametrize("case, expected", [
    ("drain-timeout", ["2026-12-22 Alpha"]), ("published", ["2026-12-22 Alpha"]),
    ("evidence-failed", None), ("evidence-raised", None), ("seal-raised", ["2026-12-22 Alpha"])])
def test_paper_seal_follows_the_evidence_not_the_website(tmp_path, monkeypatch, case, expected):
    # 2026-12-22：分析齊晒，發佈排隊超時，當晚封存一齊冇咗。
    import au_progressive_publish as P
    batch = case.startswith("evidence")
    monkeypatch.setattr(S, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("WC_AU_PROGRESSIVE_PUBLISH", "0" if batch else "1")
    _patch_evening_pre_steps(monkeypatch)
    # 真夜間步驟會讀語料、Betfair 記錄同發訊息：全部換走。
    for name in set(re.findall(r"\b(step_\w+)\(", inspect.getsource(S._evening_card) + inspect.getsource(S._evening_followups))) - {"step_review_archive"}:
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))
    good, rejected, unverified = (tmp_path / f"2026-12-22 {n}" for n in ("Alpha", "Beta", "Gamma"))
    runlog = S.RunLog("evening", date(2026, 12, 21), tmp_path / "evening.json", notify=False)
    publisher = mock.Mock()

    def finish():
        runlog.step("prediction-evidence", "ok", meetings=[
            {"meeting": good.name, "prediction_id": "p1"}, {"meeting": rejected.name, "prediction_id": "p2"},
            {"meeting": unverified.name, "status": "migration_pending", "prediction_id": None}])
        runlog.data["publication_rejected"] = {rejected.name: "evidence"}
        if case in ("drain-timeout", "seal-raised"):
            raise TimeoutError("progressive publication drain exceeded deadline")
        return {"published": {good.name: "1"}, "complete": True}

    publisher.finish.side_effect = finish
    monkeypatch.setattr(P, "ProgressivePublisher", mock.Mock(return_value=publisher))
    monkeypatch.setattr(S, "step_analyse_next_day", mock.Mock(return_value=[good, rejected, unverified]))
    evidence = mock.Mock(return_value=False)
    if case == "evidence-raised":
        evidence.side_effect = OSError("disk full")
    monkeypatch.setattr(S, "step_prediction_evidence", evidence)
    monkeypatch.setattr(S, "_card_delivery", mock.Mock(return_value=(False, True)))
    monkeypatch.setattr(S, "finish_run", mock.Mock(return_value=S.EXIT_OK))
    seal = mock.Mock(return_value=True)
    if case == "seal-raised":
        seal.side_effect = OSError("disk full")
    monkeypatch.setattr(S, "step_au_tabicl_paper", seal)
    args = _args(skip_speed_shadow=False)
    error = {"drain-timeout": TimeoutError, "seal-raised": TimeoutError, "evidence-raised": OSError}.get(case)
    if error:
        with pytest.raises(error):
            S.run_evening(runlog, args, date(2026, 12, 21))
    else:
        assert S.run_evening(runlog, args, date(2026, 12, 21)) == S.EXIT_OK
    if expected is None:
        seal.assert_not_called()
    else:
        seal.assert_called_once()
        assert [f.name for f in seal.call_args.args[1]] == expected


def test_timeout_result_stays_failed_and_seals_paper_once(tmp_path, monkeypatch):
    import au_progressive_publish as P

    monkeypatch.setenv('WC_AU_PROGRESSIVE_PUBLISH', '1')
    for name in set(re.findall(r'\b(step_\w+)\(', inspect.getsource(S._evening_card) + inspect.getsource(S._evening_followups))):
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))
    monkeypatch.setattr(S, 'close_browser', mock.Mock())
    monkeypatch.setattr(S, 'step_au_tabicl_paper', mock.Mock())
    monkeypatch.setattr(S, 'push_reflection', mock.Mock())
    monkeypatch.setattr(S, 'push_run_summary', mock.Mock())
    monkeypatch.setattr(S, 'push_betting', mock.Mock())
    good = tmp_path / '2026-12-22 Alpha Race 1-1'
    log = S.RunLog('evening', date(2026, 12, 21), tmp_path / 'run.json', notify=False)
    log.step('prediction-evidence', 'ok', meetings=[{'meeting': good.name, 'prediction_id': 'p1'}])
    log.error('progressive-publication', 'TimeoutError: deadline')
    publisher = mock.Mock()
    late = '2026-12-22 Beta Race 1-1'
    alert = mock.Mock()
    monkeypatch.setattr(S, 'alert_now', alert)
    publisher.finish.return_value = {'timeout': True, 'complete': False, 'published': {good.name: '1'},
                                     'pending': [late]}
    monkeypatch.setattr(P, 'ProgressivePublisher', mock.Mock(return_value=publisher))
    S.step_analyse_next_day.return_value = [good]
    assert S.run_evening(log, _args(skip_speed_shadow=False), date(2026, 12, 21)) == S.EXIT_FAILED
    assert log.data['status'] == 'failed'
    S.step_au_tabicl_paper.assert_called_once_with(log, [good])
    S.push_betting.assert_not_called()
    S.push_run_summary.assert_not_called()
    alert.assert_not_called()   # 超時名單跟 failed 通知一齊講，唔會多發一條


def test_card_is_published_before_forward_tests(tmp_path, monkeypatch):
    # 2026-12-23：前向測試排喺分析前面，22:30 開工到 00:34 先開始出單。
    order = []
    monkeypatch.setenv('WC_AU_PROGRESSIVE_PUBLISH', '0')
    names = set(re.findall(r'\b(step_\w+)\(', inspect.getsource(S._evening_card) + inspect.getsource(S._evening_followups)))
    for name in names:
        monkeypatch.setattr(S, name, mock.Mock(side_effect=lambda *a, _n=name, **k: order.append(_n) or True))
    monkeypatch.setattr(S, 'step_analyse_next_day', mock.Mock(side_effect=lambda *a, **k: order.append('step_analyse_next_day') or []))
    for name in ('push_reflection', 'push_run_summary', 'push_betting', '_seal_evening_paper'):
        monkeypatch.setattr(S, name, mock.Mock(side_effect=lambda *a, _n=name, **k: order.append(_n)))
    monkeypatch.setattr(S, '_card_delivery', mock.Mock(return_value=(True, True)))
    monkeypatch.setattr(S, 'finish_run', mock.Mock(side_effect=lambda *a: order.append('finish') or S.EXIT_OK))
    log = S.RunLog('evening', date(2026, 12, 21), tmp_path / 'run.json', notify=False)
    assert S.run_evening(log, _args(skip_speed_shadow=False), date(2026, 12, 21)) == S.EXIT_OK
    card = order.index('push_run_summary')
    for name in ('step_ingest_results', 'step_trainer_residual_table', 'step_trainer_residual_shadow', 'step_calibration_shadow'):
        assert order.index(name) < order.index('step_analyse_next_day'), name
    for name in set(re.findall(r'\b(step_\w+)\(', inspect.getsource(S._evening_followups))):
        assert order.index(name) > card, name
    assert order[-1] == 'finish'


def test_failed_card_still_runs_forward_tests_and_keeps_the_error(tmp_path, monkeypatch):
    follow = mock.Mock(side_effect=RuntimeError('second'))
    monkeypatch.setattr(S, '_evening_card', mock.Mock(side_effect=OSError('disk full')))
    monkeypatch.setattr(S, '_evening_followups', follow)
    alert = mock.Mock(side_effect=lambda *a: follow.assert_not_called())      # 先通知，後做夜間測試
    monkeypatch.setattr(S, 'alert_now', alert)
    log = S.RunLog('evening', date(2026, 12, 21), tmp_path / 'run.json', notify=False)
    with pytest.raises(OSError):
        S.run_evening(log, _args(skip_speed_shadow=False), date(2026, 12, 21))
    follow.assert_called_once()
    alert.assert_called_once()


def test_followup_error_neither_reruns_the_card_nor_stops_other_steps(tmp_path, monkeypatch):
    days = []
    names = set(re.findall(r'\b(step_\w+)\(', inspect.getsource(S._evening_followups)))
    assert len(names) == 20
    for name in names:
        monkeypatch.setattr(S, name, mock.Mock(side_effect=lambda *a, **k: days.append(S.os.environ['WC_AU_RUN_DAY'])))
    monkeypatch.setattr(S, 'step_speed_shadow', mock.Mock(side_effect=RuntimeError('broken')))
    monkeypatch.setattr(S, '_evening_card', mock.Mock(return_value=(True, False)))
    alert, finish = mock.Mock(), mock.Mock(return_value=S.EXIT_OK)
    monkeypatch.setattr(S, 'alert_now', alert)
    monkeypatch.setattr(S, 'finish_run', finish)
    monkeypatch.delenv('WC_AU_RUN_DAY', raising=False)
    log = S.RunLog('evening', date(2026, 12, 21), tmp_path / 'run.json', notify=False)
    S.run_evening(log, _args(skip_speed_shadow=False), date(2026, 12, 21))
    finish.assert_called_once_with(log, True, False)
    alert.assert_called_once()
    assert days == ['2026-12-21'] * 19 and 'WC_AU_RUN_DAY' not in S.os.environ


def test_retry_completed_card_notifies_only_after_verified_publication(tmp_path, monkeypatch):
    import au_run_summary

    folder, _ = _make_complete_meeting(tmp_path, with_evidence=False)
    monkeypatch.setenv("WC_AU_PROGRESSIVE_PUBLISH", "0")
    _patch_evening_pre_steps(monkeypatch)
    for name in ("step_au_tabicl_paper_health", "step_refund_pick_settlement",
                 "step_prediction_evidence", "_seal_evening_paper"):
        monkeypatch.setattr(S, name, mock.Mock(return_value=True))

    def analyse(log, *_a, **_kw):
        assert _kw["force_reanalyse"] is True
        log.meeting(folder.name, "analysed", races=[1, 2], expected=2)
        log.data["races_added"].append({"meeting": folder.name, "races": [1, 2], "complete": True})
        return [folder]

    monkeypatch.setattr(S, "step_analyse_next_day", analyse)
    verified = {"value": False}
    def dashboard(log, *_a, **_kw):
        start = datetime.fromisoformat(log.data["started_at"])
        stamp = start.isoformat()
        log.data["cloudflare_deployment"] = {
            "ok": True, "completed_at": stamp, "shadow_payload_sha256": "a" * 64,
            "verified": {"ok": verified["value"], "generated_at": stamp,
                         "live_payload_sha256": "a" * 64},
        }
        return True
    monkeypatch.setattr(S, "step_dashboard", dashboard)
    summaries = []
    monkeypatch.setattr(S, "push_run_summary", lambda log, _mode: summaries.append(au_run_summary.evening_content(log.data)))
    args = _args(skip_review=True, skip_results_ingest=True, skip_speed_shadow=True, retry_incomplete=True)
    log = S.RunLog("evening", date(2026, 12, 21), tmp_path / "first.json", notify=False)
    S._evening_card(log, args, date(2026, 12, 21))
    assert summaries == []
    S.push_betting.assert_not_called()
    verified["value"] = True
    log = S.RunLog("evening", date(2026, 12, 21), tmp_path / "retry.json", notify=False)
    S._evening_card(log, args, date(2026, 12, 21))
    assert summaries and "Randwick" in summaries[0]
    S.push_betting.assert_called_once_with(log, "2026-12-22", "list")

    def unchanged(log, *_a, **_kw):
        log.data["cloudflare_deployment"] = {"ok": True, "skipped": "no-change"}
        return True
    monkeypatch.setattr(S, "step_dashboard", unchanged)
    log = S.RunLog("evening", date(2026, 12, 21), tmp_path / "again.json", notify=False)
    S._evening_card(log, args, date(2026, 12, 21))
    assert len(summaries) == 1
    S.push_betting.assert_called_once()
