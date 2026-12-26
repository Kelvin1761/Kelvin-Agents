"""澳洲混合排名排程層：攞預測、逐場重評、核對、還原、時間上限。真引擎重評，雲端用假嘅。"""
import datetime as dt
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import au_daily_schedule as S  # noqa: E402
import au_model_blend_live as live  # noqa: E402
import au_tabicl_paper as paper  # noqa: E402
import colab_queue  # noqa: E402
from au_racing_engine import model_blend  # noqa: E402
from au_racing_engine.renderer import render_race_csv  # noqa: E402
from test_au_tabicl_paper import _digest, _make_au_meeting, _make_frozen_env  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
DAY = (NOW + dt.timedelta(days=2)).date().isoformat()
START = int(dt.datetime.fromisoformat(f"{DAY}T03:00:00+00:00").timestamp())


class Log:
    def __init__(self, mode="evening"):
        self.data, self.steps, self.warnings = {"mode": mode}, [], []
        self._refresh_attempts = set()

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))

    def warn(self, text):
        self.warnings.append(text)


# ── 攞預測 ──────────────────────────────────────────────────────────────────
@pytest.fixture
def card(tmp_path, monkeypatch):
    train, _ = _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / "au_root", day=DAY, start_epoch=START)
    path = meeting / "Race_1_Logic.json"
    logic = json.loads(path.read_text())
    for n, h in logic["horses"].items():
        h.update(jockey=f"J{n}", trainer=f"T{n}")
    path.write_text(json.dumps(logic))
    calls = []

    def cloud(queue, ident, wait):
        calls.append(ident)
        pending = queue.root / "pending" / f"{ident}.json"
        job = json.loads(pending.read_text())
        out = queue.root / "results" / ident / "attempt-1"
        out.mkdir(parents=True)
        rid = json.loads(Path(job["args"]["prepare_manifest"]).read_text())["races"]
        (out / "pred.csv").write_text("race_id,horse_no,p_win,p_top3\n" + "".join(
            f"{r},{n},{0.1 + int(n) / 20},0.5\n" for r, d in rid.items() for n in d["horses"]))
        frozen = json.loads(paper.FROZEN.read_text())
        (out / "pred_meta.json").write_text(json.dumps({
            "model": frozen["model"], "script_sha256": frozen["cloud_sha256"], "training_sha256": frozen["training_sha256"],
            "input_sha256": job["args"]["input_sha256"], "output_sha256": _digest(out / "pred.csv")}))
        job["attempt_serial"] = 1
        (queue.root / "done").mkdir(exist_ok=True)
        (queue.root / "done" / f"{ident}.json").write_text(json.dumps(job))
        pending.unlink()
        return 0

    monkeypatch.setattr(colab_queue, "run_job", cloud)
    return SimpleNamespace(meeting=meeting, train=train, root=tmp_path / "blend", calls=calls, path=path, cloud=cloud)


def _refresh(card, clock=lambda: NOW):
    return live.refresh(card.meeting, card.root, train_dir=card.train, clock=clock)


def test_refresh_writes_file_the_engine_accepts_and_reuses_it(card):
    assert _refresh(card) == "updated"
    doc = json.loads((card.meeting / model_blend.FILE_NAME).read_text())
    assert doc["seal"] == model_blend.seal(doc) and doc["date"] == DAY and set(doc["races"]) == {"1"}
    logic = json.loads(card.path.read_text())
    import os
    os.environ[model_blend.ENV] = "1"
    try:
        plan = model_blend.plan(logic, card.meeting, 1, NOW + dt.timedelta(minutes=1))
    finally:
        del os.environ[model_blend.ENV]
    assert logic[model_blend.STATUS_KEY] == {"applied": True, "reason": ""}
    assert abs(sum(d for d, _ in plan.values())) < 1e-3 and plan["5"][0] > plan["1"][0]
    # 混合分寫返入 Logic 之後，餵入模型嘅特徵一樣（已扣返），所以唔會再計
    for n, (delta, p) in plan.items():
        auto = logic["horses"][n]["python_auto"]
        auto.update(ability_score=round(auto["ability_score"] + delta, 4), model_blend_delta=delta, model_blend_p=p)
    card.path.write_text(json.dumps(logic))
    assert _refresh(card) == "unchanged" and len(card.calls) == 1


@pytest.mark.parametrize("change", ["score", "jockey"])
def test_refresh_recomputes_when_card_changes(card, change):
    _refresh(card)
    logic = json.loads(card.path.read_text())
    if change == "score":
        logic["horses"]["2"]["python_auto"]["ability_score"] += 1
    else:
        logic["horses"]["2"]["jockey"] = "New"
    card.path.write_text(json.dumps(logic))
    assert _refresh(card) == "updated" and len(card.calls) == 2


@pytest.mark.parametrize("bad", ["close", "cloud", "tampered", "card_changed"])
def test_refresh_failure_keeps_old_file(card, monkeypatch, bad):
    target = card.meeting / model_blend.FILE_NAME
    target.write_text("old")
    clock = lambda: NOW  # noqa: E731
    if bad == "close":
        clock = lambda: dt.datetime.fromtimestamp(START, dt.timezone.utc) - dt.timedelta(minutes=20)  # noqa: E731
    elif bad == "cloud":
        monkeypatch.setattr(colab_queue, "run_job", lambda *a: 0)
    else:
        def cloud(queue, ident, wait):
            card.cloud(queue, ident, wait)
            if bad == "tampered":
                with (queue.root / "results" / ident / "attempt-1/pred.csv").open("a") as f:
                    f.write("\n")
            else:
                logic = json.loads(card.path.read_text())
                logic["horses"]["2"]["python_auto"]["ability_score"] += 1
                card.path.write_text(json.dumps(logic))
        monkeypatch.setattr(colab_queue, "run_job", cloud)
    with pytest.raises((ValueError, RuntimeError)):
        _refresh(card, clock)
    assert target.read_text() == "old"
    assert bool(card.calls) == (bad in ("tampered", "card_changed"))


def _add_race(card, number, start, **change):
    """多加一場（抄第一場）；change 改每匹馬嘅欄位。"""
    card.meeting = card.meeting.rename(re.sub(r"Race 1-\d+$", f"Race 1-{number}", str(card.meeting)))
    card.path = card.meeting / "Race_1_Logic.json"
    logic = json.loads(card.path.read_text())
    logic["race_analysis"]["race_number"] = number
    for h in logic["horses"].values():
        h.update(change)
    (card.meeting / f"Race_{number}_Logic.json").write_text(json.dumps(logic))
    times = card.meeting / "Race_Start_Times.json"
    table = json.loads(times.read_text())
    table["races"][str(number)] = int(start.timestamp())
    times.write_text(json.dumps(table))


def _races(card):
    return set(json.loads((card.meeting / model_blend.FILE_NAME).read_text())["races"])


def test_refresh_only_sends_the_asked_or_still_open_races(card):
    start = dt.datetime.fromtimestamp(START, dt.timezone.utc)
    _add_race(card, 2, start + dt.timedelta(hours=3))
    assert live.refresh(card.meeting, card.root, train_dir=card.train, clock=lambda: NOW, races={2}) == "updated" and _races(card) == {"2"}
    late = lambda: start - dt.timedelta(minutes=15)  # noqa: E731    R1 就嚟開跑：只剔走 R1
    card.root = card.root.with_name("blend2")
    assert _refresh(card, late) == "unchanged"
    with pytest.raises(live.LocalProblem):
        live.refresh(card.meeting, card.root, train_dir=card.train, clock=late, races={1})
    assert len(card.calls) == 1


@pytest.mark.parametrize("bad", [[], ["1"], [0], 1, [1]])
def test_upload_gate_still_rejects_a_wrong_race_list(card, monkeypatch, bad):
    """上載閘照清單範圍由來源重砌再逐項比；亂改 `only_races` 一定唔過。"""
    import colab_job
    _add_race(card, 2, dt.datetime.fromtimestamp(START, dt.timezone.utc) + dt.timedelta(hours=3))
    seen = {}

    def cloud(queue, ident, wait):
        seen.update(json.loads((queue.root / "pending" / f"{ident}.json").read_text())["args"])
        return card.cloud(queue, ident, wait)
    monkeypatch.setattr(colab_queue, "run_job", cloud)
    live.refresh(card.meeting, card.root, train_dir=card.train, clock=lambda: NOW, races={2})
    path = Path(seen["prepare_manifest"])

    def gate():
        colab_job.validate_au_tabicl(seen["script"], seen["input"], seen["first_race_start"], manifest_path=path, clock=lambda: NOW)
    gate()
    path.write_text(json.dumps({**json.loads(path.read_text()), "only_races": bad}))
    with pytest.raises(ValueError):
        gate()


def test_incomplete_card_in_one_race_does_not_rerun_the_cloud(card):
    _add_race(card, 2, dt.datetime.fromtimestamp(START, dt.timezone.utc) + dt.timedelta(hours=1), jockey="")
    assert _refresh(card) == "updated" and _races(card) == {"1"}
    assert _refresh(card) == "unchanged" and len(card.calls) == 1
    path = card.meeting / "Race_2_Logic.json"
    logic = json.loads(path.read_text())
    for h in logic["horses"].values():
        h["jockey"] = "J"
    path.write_text(json.dumps(logic))
    assert _refresh(card) == "updated" and _races(card) == {"1", "2"}      # 資料齊咗就要補計


class _Queue:
    def __init__(self, root, rc):
        self.root, self.rc = root, rc
        root.mkdir(parents=True)
        (root / "blocked.json").write_text("{}")

    def items(self, _state):
        return []

    def recover(self, unblock=False):
        return self.rc


def test_old_unstopped_machine_blocks_new_jobs(card):
    with pytest.raises(live.StopUnverified):
        live.refresh(card.meeting, card.root, train_dir=card.train, clock=lambda: NOW, queue=_Queue(card.root / "queue", 3))
    assert not card.calls


def test_exit_codes_tell_local_cloud_and_unverified_apart(card, monkeypatch):
    for error, code in ((live.LocalProblem("x"), live.LOCAL_EXIT), (live.StopUnverified("x"), live.UNVERIFIED_EXIT), (RuntimeError("x"), 1)):
        monkeypatch.setattr(live, "refresh", lambda *a, _e=error, **k: (_ for _ in ()).throw(_e))
        assert live.main([str(card.meeting), "--root", str(card.root)]) == code
    monkeypatch.setattr(colab_queue.Queue, "recover", lambda *a, **k: 3)
    assert live.main([str(card.meeting), "--root", str(card.root), "--recover"]) == live.UNVERIFIED_EXIT


def test_cloud_job_that_ends_with_unverified_stop_is_loud(card, monkeypatch):
    def cloud(queue, ident, wait):
        card.cloud(queue, ident, wait)
        (queue.root / "blocked.json").write_text("{}")
        return 3
    monkeypatch.setattr(colab_queue, "run_job", cloud)
    monkeypatch.setattr(colab_queue.Queue, "recover", lambda *a, **k: 3)
    with pytest.raises(live.StopUnverified):
        _refresh(card)
    assert not (card.meeting / model_blend.FILE_NAME).exists()


# ── 重評同還原 ──────────────────────────────────────────────────────────────
RAW = {"1": 66.0, "2": 62.5, "3": 58.0, "4": 50.0}


def _logic(race_no, delta=None, raw=RAW, reason=""):
    horses = {}
    for i, (n, score) in enumerate(raw.items()):
        d = None if delta is None else delta * (i - 1.5)
        total = round(score + (d or 0), 4)
        auto = {"ability_score": total, "final_rank_score": total, "rank_score": total, "rank": i + 1, "grade": "C",
                **({} if d is None else {"model_blend_delta": d, "model_blend_p": .3})}
        horses[n] = {"horse_number": n, "horse_name": f"H{n}", "jockey": "J", "trainer": "T", "barrier": n, "weight": 56, "python_auto": auto}
    out = {"race_analysis": {"race_number": race_no, "going": "Good 4"}, "horses": horses}
    if delta is not None or reason:
        out["python_auto_model_blend"] = {"applied": delta is not None, "reason": reason}
    return out


def _write(folder, race_no, logic):
    (folder / f"Race_{race_no}_Logic.json").write_text(json.dumps(logic))
    (folder / f"Race_{race_no}_Auto_Analysis.md").write_text("報告 " + str(logic["horses"]["1"]["python_auto"]["ability_score"]))
    (folder / f"Race_{race_no}_Auto_Scoring.csv").write_text(render_race_csv(logic))


@pytest.fixture
def board(tmp_path, monkeypatch):
    folder = tmp_path / f"{DAY} Randwick Race 1-2"
    folder.mkdir()
    (folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Randwick", "races": {"1": START, "2": START + 2400}, "abandoned": []}))
    for r in (1, 2):
        _write(folder, r, _logic(r))
    S._merge_meeting_scoring_csv(folder, updated_races={1, 2})
    state = SimpleNamespace(folder=folder, cloud=[], scores=[], mode="ok", rc=0, recover_rc=0, alerts=[])

    def group(cmd, *, timeout, **_):
        state.cloud.append((cmd, timeout))
        if state.rc == 0:
            asked = [cmd[i + 1] for i, x in enumerate(cmd) if x == "--race"]
            (folder / model_blend.FILE_NAME).write_text(json.dumps({"races": {r: {} for r in asked}}))
        return (state.recover_rc if "--recover" in cmd else state.rc), "x"

    def score(cmd, *, timeout, env, **_):
        path = Path(cmd[2])
        race_no = int(path.name.split("_")[1])
        state.scores.append((race_no, env, timeout))
        assert path.parent != folder and (path.parent / model_blend.FILE_NAME).is_file()
        assert env[model_blend.ENV] == "1"
        if state.mode == "stale":
            _write(path.parent, race_no, _logic(race_no, reason="過期"))
        elif state.mode == "drift":
            _write(path.parent, race_no, _logic(race_no, 2.0, {**RAW, "2": 63.0}))
        elif state.mode == "lost_horse":
            _write(path.parent, race_no, _logic(race_no, 2.0, {"1": 66.0, "2": 62.5, "3": 58.0}))
        elif state.mode == "crash" and race_no == 2:
            return 1, "boom"
        else:
            _write(path.parent, race_no, _logic(race_no, 2.0))
        return 0, "ok"

    monkeypatch.setattr(paper, "_run_group", group)
    monkeypatch.setattr(S, "run_cmd", score)
    monkeypatch.setattr(S, "alert_now", lambda _log, text: state.alerts.append(text))
    monkeypatch.setenv(S.MODEL_BLEND_LIVE_ENV, "1")
    return state


def _bytes(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name != model_blend.FILE_NAME}


@pytest.mark.parametrize("off", ["switch", "prewarm"])
def test_off_touches_nothing(board, monkeypatch, off):
    before = _bytes(board.folder)
    if off == "switch":
        monkeypatch.delenv(S.MODEL_BLEND_LIVE_ENV)
    log = Log("evening-analyse" if off == "prewarm" else "evening")
    assert S.step_model_blend(log, board.folder) == []
    assert not board.cloud and not board.scores and not log.steps and _bytes(board.folder) == before


def test_blend_applies_to_race_files_and_meeting_table(board):
    log = Log()
    assert S.step_model_blend(log, board.folder) == [1, 2]
    assert S._engine_scores(board.folder, 1) == RAW
    table = (board.folder / "Meeting_Auto_Scoring.csv").read_text()
    assert "model_blend_delta" in table.splitlines()[0] and "63.0" in table
    assert log.steps[-1][1] == "ok"
    S.notify_model_blend(log)
    assert board.alerts == []
    # 再叫：已經用咗就唔再開雲端
    assert S.step_model_blend(log, board.folder) == [] and len(board.cloud) == 1


@pytest.mark.parametrize("mode", ["drift", "lost_horse"])
def test_engine_mismatch_keeps_original_bytes_and_notifies_once(board, mode):
    board.mode = mode
    before, log = _bytes(board.folder), Log()
    assert S.step_model_blend(log, board.folder) == []
    assert _bytes(board.folder) == before
    S.notify_model_blend(log)
    S.notify_model_blend(log)
    assert len(board.alerts) == 1 and "照原有模型" in board.alerts[0]


def test_one_failed_race_keeps_engine_only_there(board):
    board.mode = "crash"
    second = (board.folder / "Race_2_Logic.json").read_bytes()
    log = Log()
    assert S.step_model_blend(log, board.folder) == [1]
    assert (board.folder / "Race_2_Logic.json").read_bytes() == second and log.steps[-1][1] == "partial"
    S.notify_model_blend(log)
    assert "R2" in board.alerts[0] and "R1" not in board.alerts[0].replace("Race 1-2", "")


def test_merge_failure_restores_every_file(board, monkeypatch):
    before = _bytes(board.folder)
    monkeypatch.setattr(S, "_merge_meeting_scoring_csv", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    log = Log()
    assert S.step_model_blend(log, board.folder) == []
    assert _bytes(board.folder) == before
    assert log.data["model_blend"]["meetings"][board.folder.name]["result"] == "error"


def test_stale_prediction_is_not_reported_as_used(board):
    board.mode = "stale"
    assert S.step_model_blend(Log(), board.folder) == []
    assert S._engine_scores(board.folder, 1) == RAW


def test_cloud_failures_stop_after_two_and_timeout_recovers(board):
    board.rc = 124
    log = Log()
    for _ in range(3):
        assert S.step_model_blend(log, board.folder) == []
    assert sum("--recover" not in c for c, _ in board.cloud) == 2 and sum("--recover" in c for c, _ in board.cloud) == 2
    assert not board.scores
    assert log.data["model_blend"]["meetings"][board.folder.name]["result"] == "cloud_down"


def test_time_budget(board):
    log = Log()
    log.data["model_blend"] = {"seconds": 2350.0, "cloud_fails": 0, "meetings": {}}
    assert S.step_model_blend(log, board.folder) == [] and not board.cloud          # 成晚額度用晒
    assert S._blend_budget(board.folder, [1, 2], 0, "evening") == S.BLEND_MEETING_SECONDS
    assert S._blend_budget(board.folder, [1, 2], 1100, "morning") == 100
    assert S._blend_budget(board.folder, [1, 9], 0, "evening") == 0                 # 時間表冇呢場：唔開單，唔好拋錯


def _set_starts(board, monkeypatch, **minutes):
    """R1=分鐘、R2=分鐘；連場次資料夾名一齊改去啱嘅日子。"""
    now = dt.datetime.now(dt.timezone.utc)
    starts = {r[1:]: int((now + dt.timedelta(minutes=m)).timestamp()) for r, m in minutes.items()}
    day = dt.datetime.fromtimestamp(max(starts.values()), dt.timezone.utc).astimezone(paper.SYDNEY).date()
    (board.folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Randwick", "races": starts, "abandoned": []}))
    monkeypatch.setattr(S, "_sealed_race_start_times", lambda *_a: json.dumps(
        {"races": {r: dt.datetime.fromtimestamp(v, dt.timezone.utc).isoformat() for r, v in starts.items()}}).encode())
    return day


def test_first_race_about_to_start_does_not_block_the_last(board, monkeypatch):
    _set_starts(board, monkeypatch, r1=15, r2=180)
    first, log = (board.folder / "Race_1_Logic.json").read_bytes(), Log("morning")
    assert S.step_model_blend(log, board.folder) == [2]
    assert board.cloud[0][0][-2:] == ["--race", "2"] and "1" not in board.cloud[0][0][3:]
    assert (board.folder / "Race_1_Logic.json").read_bytes() == first
    S.notify_model_blend(log)
    assert "：R1 照原有模型" in board.alerts[0]


def test_no_cloud_job_without_enough_time_left(board, monkeypatch):
    log = Log("morning")
    log.data["model_blend"] = {"seconds": S.BLEND_TOTAL_DEFAULT - S.BLEND_CLOUD_SECONDS, "cloud_fails": 0, "meetings": {}}
    before = _bytes(board.folder)
    assert S.step_model_blend(log, board.folder) == [] and not board.cloud and _bytes(board.folder) == before
    assert log.steps[-1][2]["result"] == "no_time"


def test_cloud_limits_fit_inside_the_outer_kill():
    assert live.JOB_TIMEOUT + 60 + live.CAPACITY_WAIT < S.BLEND_CLOUD_SECONDS      # exec 本身多畀 60 秒


@pytest.mark.parametrize("rc", [1, live.LOCAL_EXIT, 124])
def test_failed_fetch_never_reuses_the_old_prediction_file(board, rc):
    (board.folder / model_blend.FILE_NAME).write_text(json.dumps({"races": {"1": {}, "2": {}}}))
    board.rc, before = rc, _bytes(board.folder)
    assert S.step_model_blend(Log(), board.folder) == []
    assert not board.scores and _bytes(board.folder) == before


def test_local_problems_never_count_as_cloud_failures(board):
    board.rc, log = live.LOCAL_EXIT, Log("morning")
    for _ in range(3):
        S.step_model_blend(log, board.folder)
    assert len(board.cloud) == 3 and log.data["model_blend"]["cloud_fails"] == 0 and log.steps[-1][2]["result"] == "not_ready"
    board.rc = 0
    assert S.step_model_blend(log, board.folder) == [1, 2]


@pytest.mark.parametrize("rc,recover_rc", [(124, live.UNVERIFIED_EXIT), (live.UNVERIFIED_EXIT, 0)])
def test_unverified_cloud_stop_alerts_and_blocks_this_run(board, rc, recover_rc):
    board.rc, board.recover_rc, log = rc, recover_rc, Log()
    assert S.step_model_blend(log, board.folder) == []
    calls = len(board.cloud)
    assert len(board.alerts) == 1 and "未能核實雲端機已經停" in board.alerts[0]
    board.rc = 0
    assert S.step_model_blend(log, board.folder) == [] and len(board.cloud) == calls and len(board.alerts) == 1


def test_races_without_prediction_are_not_rescored(board, monkeypatch):
    real = paper._run_group

    def only_two(cmd, **k):
        out = real(cmd, **k)
        (board.folder / model_blend.FILE_NAME).write_text(json.dumps({"races": {"2": {}}}))
        return out
    monkeypatch.setattr(paper, "_run_group", only_two)
    assert S.step_model_blend(Log(), board.folder) == [2] and [r for r, *_ in board.scores] == [2]


def test_small_field_is_not_reported_as_missing(board):
    _write(board.folder, 1, _logic(1, raw={"1": 66.0, "2": 60.0, "3": 55.0}))
    log = Log()
    assert S.step_model_blend(log, board.folder) == [2]
    S.notify_model_blend(log)
    assert log.steps[-1][1] == "ok" and board.alerts == []


def test_rollback_leaves_a_started_race_alone(board, monkeypatch):
    before, started = _bytes(board.folder), []
    monkeypatch.setattr(S, "_race_is_future", lambda _f, r: r not in started)

    def broken(folder, **_k):
        if not started:
            started.append(1)                 # R1 已經換咗檔，跟住就開跑，合併先出事
            raise OSError("disk")
    monkeypatch.setattr(S, "_merge_meeting_scoring_csv", broken)
    log = Log("morning")
    assert S.step_model_blend(log, board.folder) == [1]
    after = _bytes(board.folder)
    assert after["Race_1_Logic.json"] != before["Race_1_Logic.json"]           # 開跑後冇再覆寫
    assert {k: v for k, v in after.items() if not k.startswith("Race_1_")} == {k: v for k, v in before.items() if not k.startswith("Race_1_")}
    assert any("已開跑所以冇還原" in w for w in log.warnings) and log.steps[-1][1] == "partial"


def test_same_missing_races_are_told_once_across_calls(board):
    board.rc, log = 1, Log("morning")
    for _ in range(2):
        S.step_model_blend(log, board.folder)
        S.notify_model_blend(log)
    assert len(board.alerts) == 1


# ── 早更封存 ────────────────────────────────────────────────────────────────
@pytest.fixture
def morning(board, monkeypatch):
    """真 `step_analyse_next_day` ＋真 `step_prediction_evidence`；只換走出網同建快照。"""
    board.sealed = []

    def seal(_log, folder, race_no, _root):
        board.sealed.append((race_no, S._blend_applied(folder, race_no)))
        return {"race": race_no}
    monkeypatch.setattr(S, "_seal_one_race_evidence", seal)
    monkeypatch.setattr(S, "_unchanged_refresh_seal", lambda *_a: False)
    log = Log("morning")
    log._refresh_attempts, log._refresh_seals, log._pending_refresh_seals = set(), {}, {}
    return SimpleNamespace(board=board, log=log)


def test_morning_blend_after_a_partial_refresh_seals_every_rewritten_race(morning):
    board, log = morning.board, morning.log
    log.data["per_race_refreshed"] = {board.folder.name: [2]}                  # 覆核嗰步只重評過 R2
    assert S.step_model_blend(log, board.folder) == [1, 2]
    S.seal_blended_races(log, board.folder)
    assert log.data["per_race_refreshed"][board.folder.name] == [1, 2]
    assert board.sealed == [(1, True), (2, True)] and {r for _, r in log._refresh_seals} == {1, 2}


def test_later_refresh_cannot_drop_blended_races_from_the_final_seal(morning):
    board, log = morning.board, morning.log
    S.step_model_blend(log, board.folder)
    log.data["per_race_refreshed"] = {board.folder.name: [2]}                  # 之後補賠率又覆寫咗清單
    S.add_blended_races(log)
    assert log.data["per_race_refreshed"][board.folder.name] == [1, 2]


def test_new_meeting_keeps_all_its_races_when_only_some_were_blended(morning, monkeypatch):
    board, log = morning.board, morning.log
    monkeypatch.setattr(S, "_blend_open", lambda _f, r: r == 2)
    assert S.step_model_blend(log, board.folder) == [2]
    S.seal_blended_races(log, board.folder)
    assert log.data["per_race_refreshed"][board.folder.name] == [1, 2]


def test_failed_seal_after_blend_stops_publication(morning, monkeypatch):
    board, log = morning.board, morning.log
    log.error = lambda *a: log.warnings.append(a)
    monkeypatch.setattr(S, "_seal_one_race_evidence", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
    S.step_model_blend(log, board.folder)
    S.seal_blended_races(log, board.folder)
    assert S._check_refresh_cutoffs(log) is False


@pytest.mark.parametrize("sealed", [True, False])
def test_race_about_to_start_is_never_rewritten_again(morning, monkeypatch, sealed):
    board, log = morning.board, morning.log
    _set_starts(board, monkeypatch, r1=20, r2=25)
    if sealed:
        log._refresh_seals[(board.folder, 1)] = {"x": 1}
    before = _bytes(board.folder)
    assert S.step_model_blend(log, board.folder) == [] and not board.cloud and _bytes(board.folder) == before
    assert log.steps[-1][2]["result"] == "too_close"


@pytest.mark.parametrize("mode,publisher", [("morning", False), ("evening", True), ("evening", False)])
def test_analyse_step_seals_blended_races_itself_only_without_a_publisher(morning, monkeypatch, mode, publisher):
    """真排程迴圈：場次昨晚已分析好，早更補混合；晚更由 on_complete 封存。"""
    board, log = morning.board, morning.log
    log.data["mode"] = mode
    log.meeting = log.error = lambda *a, **k: None
    order = []
    monkeypatch.setattr(S, "analyse_one_meeting", lambda *a, **k: (board.folder, True, False))
    monkeypatch.setattr(S, "record_race_start_times", lambda *a, **k: None)
    real = S.step_model_blend
    monkeypatch.setattr(S, "step_model_blend", lambda *a, **k: order.append("blend") or real(*a, **k))
    got = S.step_analyse_next_day(log, dt.date.fromisoformat(DAY), on_complete=(lambda _f: order.append("publish")) if publisher else None,
                                  discovered={"target": DAY, "planned": [{"venue": "Randwick"}], "first_starts": {}, "race_starts": {}})
    assert got == [board.folder]
    if mode == "evening":
        assert order == (["blend", "publish"] if publisher else ["blend"]) and board.sealed == []
        assert not log.data.get("per_race_refreshed")
    else:
        assert order == ["blend"] and board.sealed == [(1, True), (2, True)]


def test_started_race_is_never_rewritten(board, monkeypatch):
    monkeypatch.setattr(S, "_race_is_future", lambda _f, r: r == 2)
    first = (board.folder / "Race_1_Logic.json").read_bytes()
    assert S.step_model_blend(Log(), board.folder) == [2]
    assert (board.folder / "Race_1_Logic.json").read_bytes() == first


def test_real_engine_end_to_end(tmp_path, monkeypatch):
    """真評分程式（獨立行程）評兩次：只有雲端嗰步係假。"""
    sys.path.insert(0, str(HERE.parents[1] / "au_wong_choi_auto/tests"))
    from test_market_reference import _logic as market_logic
    folder = tmp_path / f"{DAY} Randwick Race 1-1"
    folder.mkdir()
    (folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Randwick", "races": {"1": START}, "abandoned": []}))
    data = market_logic(with_odds=False)
    data["race_analysis"]["race_number"] = 1
    for i, h in enumerate(data["horses"].values(), 1):
        h.update(barrier=str(i), jockey=f"J{i}", trainer=f"T{i}", weight=55)
    path = folder / "Race_1_Logic.json"
    path.write_text(json.dumps(data, ensure_ascii=False))
    rc, out = S.run_cmd([sys.executable, S.AU_AUTO_ORCH, str(path)])
    assert rc == 0, out
    S._merge_meeting_scoring_csv(folder, updated_races={1})
    before = S._engine_scores(folder, 1)

    def group(cmd, **_):
        horses = json.loads(path.read_text())["horses"]
        doc = {"schema": 1, "date": DAY, "meeting": folder.name, "generated_at": NOW.isoformat(), "races": {"1": {
            "start_utc": f"{DAY}T03:00:00+00:00", "horses": {n: {"p": i / 20, "engine_score": before[n],
                                                                "fingerprint": model_blend.fingerprint(h)} for i, (n, h) in enumerate(horses.items(), 1)}}}}
        (folder / model_blend.FILE_NAME).write_text(json.dumps({**doc, "seal": model_blend.seal(doc)}))
        return 0, "ok"

    monkeypatch.setattr(paper, "_run_group", group)
    monkeypatch.setenv(S.MODEL_BLEND_LIVE_ENV, "1")
    log = Log()
    assert S.step_model_blend(log, folder) == [1], (log.steps, log.warnings)
    after = json.loads(path.read_text())
    assert S._engine_scores(folder, 1) == pytest.approx(before, abs=3e-4)
    assert abs(sum(h["python_auto"]["model_blend_delta"] for h in after["horses"].values())) < 1e-3
    assert model_blend.LABEL in (folder / "Race_1_Auto_Analysis.md").read_text()
    assert "model_blend_delta" in (folder / "Meeting_Auto_Scoring.csv").read_text().splitlines()[0]


def test_recover_requires_no_running_jobs():
    queue = SimpleNamespace(recover=lambda **kw: 0, items=lambda state: [(None, {})])
    with pytest.raises(live.StopUnverified):
        live._recover(queue)


def test_recover_io_error_is_unverified():
    def broken(**kw):
        raise OSError('cannot inspect cloud')
    with pytest.raises(live.StopUnverified):
        live._recover(SimpleNamespace(recover=broken))


def test_started_rewritten_race_requires_evidence(tmp_path, monkeypatch):
    folder = tmp_path / 'meeting'
    log = Log('early')
    log.data['per_race_refreshed'] = {folder.name: [1]}
    log._refresh_attempts, log._refresh_seals, log._pending_refresh_seals = set(), {}, {}
    log.error = lambda *args: None
    monkeypatch.setattr(S, '_race_is_future', lambda *args: False)
    monkeypatch.setattr(S, '_race_start_status', lambda *args, **kwargs: 'started')
    S.step_prediction_evidence(log, [folder], early=True)
    assert not S._check_refresh_cutoffs(log)


def test_unverified_cloud_skips_evening_paper(monkeypatch):
    log = Log()
    log.data['model_blend'] = {'cloud_unverified': True}
    log.data['steps'] = [{'step': 'prediction-evidence', 'status': 'ok', 'meetings': [{'meeting': 'm', 'prediction_id': 'x'}]}]
    called = []
    monkeypatch.setattr(S, 'step_au_tabicl_paper', lambda *args: called.append(True))
    S._seal_evening_paper(log, SimpleNamespace(skip_deploy=False, skip_analysis=False), [Path('m')])
    assert not called


def test_existing_prediction_still_checks_unverified_cloud(card, monkeypatch):
    assert _refresh(card) == 'updated'
    queue = colab_queue.Queue(card.root / 'queue')
    monkeypatch.setattr(queue, 'items', lambda state: (_ for _ in ()).throw(ValueError('bad queue')) if state == 'running' else [])
    monkeypatch.setattr(queue, 'recover', lambda **kwargs: (_ for _ in ()).throw(ValueError('bad queue')))
    with pytest.raises(live.StopUnverified):
        live.refresh(card.meeting, card.root, train_dir=card.train, clock=lambda: NOW, queue=queue)


def test_blend_seal_only_marks_rewritten_races(tmp_path, monkeypatch):
    log = Log('morning')
    log.data['model_blend'] = {'rewritten': {tmp_path.name: [2]}}
    monkeypatch.setattr(S, 'race_numbers', lambda folder: [1, 2])
    monkeypatch.setattr(S, '_race_is_future', lambda folder, race: race == 2)
    seen = []
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda log, folders, early: seen.extend(log.data['per_race_refreshed'][tmp_path.name]))
    S.seal_blended_races(log, tmp_path)
    assert seen == [2]
