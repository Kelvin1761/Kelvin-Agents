"""I278：排程部署成功先有收據；後面一次失敗唔可以頂走已上板嗰份。"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / ".agents/skills/hkjc_racing/hkjc_daily_auto"))
sys.path.insert(0, str(ROOT / ".agents/skills/shared_racing/race_reflector/scripts"))

import hkjc_daily_schedule as schedule  # noqa: E402
import unified_reflector_core as core  # noqa: E402
from shared_wong_choi.dashboard_payload_digest import payload_digest  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verified_fixture import official_meeting  # noqa: E402

MEETING = {"date": "2027-01-03", "venue": "ShaTin", "course": "ST", "url": "fixture"}


def _official(folder):
    """官方格式全日賽果（R1 三匹，配排位表）：統一入口判完整。"""
    return official_meeting(folder, {1: [{"pos": str(n), "horse_no": str(n), "horse_name": f"馬{n}"} for n in (1, 2, 3)]},
                            name=f"{folder.name}_全日賽果.json")


@pytest.fixture
def run(tmp_path, monkeypatch):
    """真 `_run_prerace_impl`＋真封存；只有評分、部署同外部服務係假。`fail` 揀邊步失敗。"""
    folder = tmp_path / "2027-01-03_ShaTin"
    folder.mkdir()
    for race in (1, 2):
        (folder / f"01-03 Race {race} 排位表.md").write_text(f"時間: {12 + race}:00\n", encoding="utf-8")
    now, fail, sent, sealed = {}, set(), [], []
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    monkeypatch.setattr(schedule, "now_local", lambda: now["at"])
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2027, 1, 3))
    monkeypatch.setattr(schedule, "meeting_dir_for", lambda *a, **k: folder)
    monkeypatch.setattr(schedule, "capture_prerace_odds", lambda *a: {})
    monkeypatch.setattr(schedule, "apply_model_blend", lambda *a: "off")
    monkeypatch.setattr(schedule, "_shadow_deadline", lambda *a: 0)
    monkeypatch.setattr(schedule, "step_exotic_shadow", lambda *a: sealed.append("exotic"))
    monkeypatch.setattr(schedule, "write_l200c_shadow", lambda _m, snap: sealed.append(snap.name))
    monkeypatch.setattr(schedule, "remind_foreign_horses", lambda *a: None)
    monkeypatch.setattr(schedule, "mirror_meeting", lambda *a: {"status": "ok", "copied": 0})
    monkeypatch.setattr(schedule, "notify", lambda text, **k: sent.append(text) or True)
    monkeypatch.setattr(schedule, "check_data_contract", lambda *a: ["dead-field"] if "contract" in fail else [])

    def evidence(**_kwargs):
        if "evidence" in fail:
            raise ValueError("evidence")
        return {}

    def score(cmd, **_kwargs):
        for race in (1, 2):
            (folder / f"Race_{race}_Logic.json").write_text(json.dumps({"horses": {"1": {
                "horse_name": "馬", "python_auto": {"ability_score": 60 + now["at"].minute / 10, "rank": 1}}}, "run": now["at"].isoformat()}))
            (folder / f"Race_{race}_Auto_Scoring.csv").write_text(f"race_number\n{race}\n")
        rows = "race_number,horse_number,horse_name,ability_score,rank\n" + "".join(
            f"{race},1,馬,{60 + now['at'].minute / 10},1\n" for race in (1, 2))
        (folder / "HKJC_Auto_Scoring.csv").write_text(rows)
        return 0, "ok"

    def deploy(*_dirs):
        sealed.append("deploy")
        if "deploy" in fail:
            return 1, "failed"
        if "timeout" in fail:
            return 124, "TIMEOUT"
        payload = {"meta": {"generated_at": "x"}, "races": {"2027-01-03|ShaTin": {"races_by_analyst": {
            "Kelvin": [{"race_number": r, "horses": [{"horse_number": 1, "horse_name": "馬", "rank": 1,
                                                      "ability_score": 60 + now["at"].minute / 10}]} for r in (1, 2)]}}}}
        path = schedule.deployed_payload_path(folder)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(payload))
        if "rescored" in fail:
            (folder / "Race_1_Logic.json").write_text("{}")
        return 0, "" if "digest" in fail else f"WC_DASHBOARD_JSON_SHA256_V1: {payload_digest(payload)}"

    monkeypatch.setattr(schedule, "record_prediction_decision_if_configured", evidence)
    monkeypatch.setattr(schedule, "run_cmd", score)
    monkeypatch.setattr(schedule, "publish_dashboard_meetings", deploy)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now["at"].astimezone(tz)

    monkeypatch.setattr(schedule, "datetime", Clock)
    state = {}

    def go(clock, *steps):
        now["at"] = datetime.fromisoformat(f"2027-01-03T{clock}:00+08:00")
        fail.clear()
        fail.update(steps)
        return schedule._run_prerace_impl(state, tmp_path / "state.json", meeting=MEETING, force=True, collect_speedpro=False)

    go.folder, go.state, go.sent, go.now, go.sealed = folder, state, sent, now, sealed
    return go


@pytest.mark.parametrize("step", ["contract", "evidence", "deploy"])
def test_eleven_oclock_board_is_graded_when_noon_fails(run, step):
    assert run("11:00") == schedule.EXIT_OK
    board = core.select_prerace_snapshot(run.folder)[0]
    assert run("12:00", step) != schedule.EXIT_OK
    sealed = sorted(p.name for p in (run.folder / "Prediction_Snapshots").iterdir())
    assert len(sealed) == 2 and board.name == sealed[0]
    assert core.select_prerace_snapshot(run.folder)[0] == (None if step == "deploy" else board)
    assert run("12:30") == schedule.EXIT_OK
    assert core.select_prerace_snapshot(run.folder)[0] != board


@pytest.mark.parametrize("problem", ["digest", "rescored"])
def test_board_without_a_provable_receipt_is_not_a_success(run, problem):
    assert run("11:00", problem) == schedule.EXIT_TEMPORARY
    assert schedule._CONTROL_OUTCOME["reason"] == "publication_receipt_unverified"
    record = run.state["meetings"]["2027-01-03|ShaTin"]
    assert record["recovery_pending"] and "last_prerace_success" not in record
    assert "收據未核實" in run.sent[-1]
    assert core.select_prerace_snapshot(run.folder)[0] is None
    assert not schedule.deployed_payload_path(run.folder).exists()


@pytest.mark.parametrize("problem", ["digest", "timeout"])
def test_noon_board_that_cannot_be_proved_never_falls_back_to_eleven(run, problem):
    assert run("11:00") == schedule.EXIT_OK
    assert run("12:00", problem) == schedule.EXIT_TEMPORARY
    assert core.select_prerace_snapshot(run.folder)[0] is None
    assert run("12:30") == schedule.EXIT_OK
    receipt = json.loads(sorted((run.folder / "HKJC_Publication_Receipts").glob("*.json"))[-1].read_text())
    assert schedule._CONTROL_OUTCOME["publication_run_id"] == receipt["run_id"]
    assert core.select_prerace_snapshot(run.folder)[0].name == receipt["snapshot"]


def test_no_deploy_when_the_attempt_cannot_be_recorded(run, monkeypatch):
    def full(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(schedule.publication, "begin_publication", full)
    assert run("11:00") == schedule.EXIT_TEMPORARY and "deploy" not in run.sealed
    monkeypatch.setattr(schedule.publication, "RECEIPT_CUTOVER", date(2027, 2, 1))
    assert run("11:10") == schedule.EXIT_OK and "deploy" in run.sealed


def test_before_the_cutover_a_missing_receipt_only_logs(run, monkeypatch):
    monkeypatch.setattr(schedule.publication, "RECEIPT_CUTOVER", date(2027, 2, 1))
    assert run("11:00", "digest") == schedule.EXIT_OK
    assert not any("收據" in text for text in run.sent)


def _open_l200c(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(schedule.forward_tracker, "FORWARD_TESTS", [SimpleNamespace(kind="l200c", decided="")])


@pytest.mark.parametrize("step", ["contract", "evidence", "deploy", "digest"])
def test_exotic_waits_for_a_proven_board_but_l200c_is_ready_for_it(run, monkeypatch, step):
    """組合對照成日得一份，要等上板；L200C 逐份快照各自封，部署前封今次塊板先讀到，forward 只讀已發佈嗰份。"""
    _open_l200c(monkeypatch)
    assert run("11:00", step) != schedule.EXIT_OK
    assert "exotic" not in run.sealed
    run.sealed.clear()
    assert run("12:00") == schedule.EXIT_OK
    assert run.sealed == [core.select_prerace_snapshot(run.folder)[0].name, "deploy", "exotic"]


def test_before_the_cutover_shadows_keep_their_old_place(run, monkeypatch):
    _open_l200c(monkeypatch)
    monkeypatch.setattr(schedule.publication, "RECEIPT_CUTOVER", date(2027, 2, 1))
    assert run("11:00") == schedule.EXIT_OK
    assert run.sealed[0] == "exotic" and run.sealed[2] == "deploy"


def test_deploy_is_asked_for_the_exact_payload_and_old_copies_are_removed(tmp_path, monkeypatch):
    stale = schedule.deployed_payload_path(tmp_path)
    stale.parent.mkdir()
    stale.write_text("old")
    monkeypatch.setattr(schedule, "build_dashboard_snapshot", lambda *a: tmp_path / "merged.json")
    seen = []
    monkeypatch.setattr(schedule, "run_cmd", lambda cmd, **k: seen.append((stale.exists(), k["env_overlay"])) or (0, ""))
    assert schedule.publish_dashboard_meetings(tmp_path)[0] == 0
    assert seen[0][0] is False and seen[0][1]["WC_DASHBOARD_JSON_COPY"] == str(stale)
    assert 'cp "$JSON_OUT" "$WC_DASHBOARD_JSON_COPY"' in (ROOT / "Horse_Racing_Dashboard/deploy.sh").read_text()


def test_unverified_day_waits_for_results_then_closes_once(tmp_path, monkeypatch):
    folder = tmp_path / "2027-01-03_ShaTin"
    folder.mkdir()
    (folder / "Race_1_Logic.json").write_text("{}")
    sent, stored, boards, sections, commands, benter = [], [], [], [], [], []
    outcomes = iter([{"status": "failed", "error": "disk"}, {"status": "ok", "copied": 1}])
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2027, 1, 4))
    monkeypatch.setattr(schedule, "step_benter_stage2", lambda meetings: benter.append(list(meetings)))
    monkeypatch.setattr(schedule, "benter_retry_meetings", lambda: [folder] if list(folder.glob('*全日賽果.json')) else [])
    def extract(cmd, **kwargs):
        commands.append(cmd)
        if str(schedule.RAIL_DRAW_REFRESH) in cmd:
            return 0, "ok"
        _official(folder)   # 覆盤抽到完整賽果，但收據核實唔到
        return 1, f"❌ {schedule.publication.UNVERIFIED}：x"
    monkeypatch.setattr(schedule, "run_cmd", extract)
    monkeypatch.setattr(schedule, "store_meeting_results", lambda m: stored.append(m) or {"stored": next(outcomes)})
    monkeypatch.setattr(schedule, "refresh_dashboard_after_results", lambda *a, **k: boards.append(k["meeting_dirs"]) or True)
    monkeypatch.setattr(schedule, "update_pit_sections_async", lambda: sections.append("pit"))
    monkeypatch.setattr(schedule, "update_calibration_shadow_async", lambda: sections.append("fit"))
    monkeypatch.setattr(schedule, "notify", lambda text, **k: sent.append(text) or True)
    state = {"meetings": {}}
    assert schedule.run_postrace(state, tmp_path / "state.json") == schedule.EXIT_TEMPORARY   # 賽果未入庫
    assert not sent and schedule.pending_postrace_meetings(state=state) == [folder]
    assert schedule.run_postrace(state, tmp_path / "state.json") == schedule.EXIT_OK
    schedule.run_postrace(state, tmp_path / "state.json")
    assert benter[0] == [] and [folder] in benter
    assert stored == [folder, folder] and len(sent) == 1 and "唔計入正式覆盤" in sent[0]   # 冇「覆盤完成」
    assert boards == [[folder]] and sections == ["pit", "fit"]
    assert any(str(schedule.RAIL_DRAW_REFRESH) in cmd for cmd in commands)
    assert schedule.pending_postrace_meetings(state=state) == []


def test_unverified_completion_persists_followup_atomically(tmp_path, monkeypatch):
    folder = tmp_path / '2027-01-03_ShaTin'
    folder.mkdir()
    (folder / 'Race_1_Logic.json').write_text('{}')
    _official(folder)
    state = {'meetings': {}}
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2027, 1, 4))
    monkeypatch.setattr(schedule, 'step_benter_stage2', lambda *a: None)
    monkeypatch.setattr(schedule, 'benter_retry_meetings', lambda: [])
    monkeypatch.setattr(schedule, 'run_cmd', lambda cmd, **k: (0, 'ok') if str(schedule.RAIL_DRAW_REFRESH) in cmd else (1, schedule.publication.UNVERIFIED))
    monkeypatch.setattr(schedule, 'store_meeting_results', lambda m: {'stored': {'status': 'ok'}})
    def interrupt(path, value):
        if value.get('meetings', {}).get(folder.name, {}).get('review_unverified'):
            assert str(folder) in value.get('postrace_followup', [])
            raise RuntimeError('interrupted after save')
    monkeypatch.setattr(schedule, 'save_state', interrupt)
    with pytest.raises(RuntimeError, match='interrupted'):
        schedule.run_postrace(state, tmp_path / 'state.json')


def test_deploy_outcome_distinguishes_skipped_from_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'build_dashboard_snapshot', lambda *a: None)
    result = schedule.publish_dashboard_meetings(tmp_path)
    assert result.outcome == 'not_submitted'
    marked = []
    monkeypatch.setattr(schedule.publication, 'mark_not_published', lambda *a: marked.append(a))
    schedule.record_not_published(tmp_path, 'a', result.outcome)
    schedule.record_not_published(tmp_path, 'b', 'unknown')
    assert marked == [(tmp_path, 'a')]
    monkeypatch.setattr(schedule, 'build_dashboard_snapshot', lambda *a: tmp_path / 'snapshot')
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **kw: (1, 'connection lost'))
    assert schedule.publish_dashboard_meetings(tmp_path).outcome == 'unknown'
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **kw: (0, 'ok'))
    assert schedule.publish_dashboard_meetings(tmp_path).outcome == 'submitted'


def test_unverified_notification_retries_until_sent(tmp_path, monkeypatch):
    state = {'meetings': {'2027-01-03_ShaTin': {'review_unverified': 'x', 'review_unverified_notice_pending': True}}}
    sent = []
    monkeypatch.setattr(schedule, 'step_benter_stage2', lambda *a: None)
    monkeypatch.setattr(schedule, 'benter_retry_meetings', lambda: [])
    monkeypatch.setattr(schedule, 'pending_postrace_meetings', lambda **k: [])
    monkeypatch.setattr(schedule, 'set_control_outcome', lambda *a, **k: None)
    monkeypatch.setattr(schedule, 'save_state', lambda *a: None)
    monkeypatch.setattr(schedule, 'notify', lambda message, **kw: sent.append(message) or len(sent) > 1)
    schedule.run_postrace(state, tmp_path / 'state.json')
    assert state['meetings']['2027-01-03_ShaTin']['review_unverified_notice_pending']
    schedule.run_postrace(state, tmp_path / 'state.json')
    assert len(sent) == 2
    assert 'review_unverified_notice_pending' not in state['meetings']['2027-01-03_ShaTin']
    schedule.run_postrace(state, tmp_path / 'state.json')
    assert len(sent) == 2


def test_successful_review_saves_followup_with_completion(tmp_path, monkeypatch):
    folder = tmp_path / '2027-01-03_ShaTin'
    folder.mkdir()
    _official(folder)
    state = {'meetings': {}}
    monkeypatch.setattr(schedule, 'step_benter_stage2', lambda *a: None)
    monkeypatch.setattr(schedule, 'benter_retry_meetings', lambda: [])
    monkeypatch.setattr(schedule, 'pending_postrace_meetings', lambda **k: [folder])
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (0, 'HKJC_REVIEW_SNAPSHOT_SHA256=' + 'a' * 64))
    monkeypatch.setattr(schedule, 'capture_postrace_artifacts', lambda *a, **k: ())
    monkeypatch.setattr(schedule, 'record_settlement_for_event', lambda **k: {})
    monkeypatch.setattr(schedule, 'mirror_meeting', lambda *a: {})
    monkeypatch.setattr(schedule, 'store_meeting_results', lambda *a: {'stored': {'status': 'ok'}})
    def interrupt(path, value):
        if value.get('meetings', {}).get(folder.name, {}).get('last_reflector_success'):
            assert str(folder) in value.get('postrace_followup', [])
            raise RuntimeError('interrupted after save')
    monkeypatch.setattr(schedule, 'save_state', interrupt)
    with pytest.raises(RuntimeError, match='interrupted'):
        schedule.run_postrace(state, tmp_path / 'state.json')


def test_explicit_pre_submit_failure_is_not_submitted(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'build_dashboard_snapshot', lambda *a: tmp_path / 'snapshot')
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (1, 'preflight failed\nWC_DEPLOY_OUTCOME_V1: not_submitted'))
    assert schedule.publish_dashboard_meetings(tmp_path).outcome == 'not_submitted'


def test_failed_deployment_removes_payload_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'build_dashboard_snapshot', lambda *a: tmp_path / 'snapshot')
    copy = schedule.deployed_payload_path(tmp_path)
    copy.parent.mkdir()
    def fail(*args, **kwargs):
        copy.write_text('temporary payload')
        return 1, 'connection lost'
    monkeypatch.setattr(schedule, 'run_cmd', fail)
    assert schedule.publish_dashboard_meetings(tmp_path).outcome == 'unknown'
    assert not copy.exists()


def test_lock_timeout_is_a_known_unsubmitted_deployment(tmp_path, monkeypatch):
    from contextlib import contextmanager
    @contextmanager
    def busy():
        raise TimeoutError('lock busy')
        yield
    monkeypatch.setattr(schedule, 'publication_lock', busy)
    result = schedule.publish_dashboard_meetings(tmp_path)
    assert result.outcome == 'not_submitted'
    assert result[0] != 0


def test_unverified_day_still_settles_independent_shadows(tmp_path, monkeypatch):
    meeting = tmp_path / '2027-01-03_ShaTin'
    meeting.mkdir()
    reverse = meeting / 'Prediction_Snapshots' / 'Reverse_Bias'
    reverse.mkdir(parents=True)
    (reverse / 'reverse_bias_after_R1_test.json').write_text('{}')
    (meeting / 'HKJC_Exotic_Shadow.json').write_text('{}')
    calls = []
    monkeypatch.setattr(schedule, 'run_cmd', lambda cmd, **kw: calls.append(cmd) or (0, '{"status":"settled"}'))
    monkeypatch.setattr(schedule, 'step_exotic_shadow', lambda *args: calls.append(args) or 'settled')
    assert schedule.settle_unverified_shadows(meeting, tmp_path / 'state.json')
    assert len(calls) == 2
    monkeypatch.setattr(schedule, 'step_exotic_shadow', lambda *args: 'settle_error')
    assert not schedule.settle_unverified_shadows(meeting, tmp_path / 'state.json')


def test_reflector_snapshot_digest_requires_one_unambiguous_marker():
    digest = 'a' * 64
    assert schedule.reflector_snapshot_digest('HKJC_REVIEW_SNAPSHOT_SHA256=' + digest + '\n') == digest
    for text in ('', 'HKJC_REVIEW_SNAPSHOT_SHA256=bad\n',
                 'HKJC_REVIEW_SNAPSHOT_SHA256=' + digest + '\nHKJC_REVIEW_SNAPSHOT_SHA256=' + 'b' * 64):
        with pytest.raises(ValueError):
            schedule.reflector_snapshot_digest(text)


def test_unverified_shadow_error_does_not_block_closure(tmp_path, monkeypatch):
    folder = tmp_path / '2027-01-03_ShaTin'
    folder.mkdir()
    (folder / 'Race_1_Logic.json').write_text('{}')
    _official(folder)
    state = {'meetings': {}}
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2027, 1, 4))
    monkeypatch.setattr(schedule, 'step_benter_stage2', lambda *a: None)
    monkeypatch.setattr(schedule, 'benter_retry_meetings', lambda: [])
    monkeypatch.setattr(schedule, 'run_cmd', lambda cmd, **k: (0, 'ok') if str(schedule.RAIL_DRAW_REFRESH) in cmd else (1, schedule.publication.UNVERIFIED))
    monkeypatch.setattr(schedule, 'store_meeting_results', lambda m: {'stored': {'status': 'ok'}})
    monkeypatch.setattr(schedule, 'settle_unverified_shadows', lambda *a: False)
    monkeypatch.setattr(schedule, 'refresh_dashboard_after_results', lambda *a, **k: True)
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: None)
    monkeypatch.setattr(schedule, 'update_calibration_shadow_async', lambda: None)
    monkeypatch.setattr(schedule, 'notify', lambda *a, **k: True)
    schedule.run_postrace(state, tmp_path / 'state.json')
    assert state['meetings'][folder.name]['review_unverified']
    assert state['meetings'][folder.name]['shadow_settlement_pending']
    monkeypatch.setattr(schedule, 'settle_unverified_shadows', lambda *a: True)
    schedule.run_postrace(state, tmp_path / 'state.json')
    assert 'shadow_settlement_pending' not in state['meetings'][folder.name]
