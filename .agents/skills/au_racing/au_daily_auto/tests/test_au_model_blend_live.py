"""澳洲混合排名排程層：攞預測、逐場重評、核對、還原、時間上限。真引擎重評，雲端用假嘅。"""
import datetime as dt
import json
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


# ── 重評同還原 ──────────────────────────────────────────────────────────────
RAW = {"1": 66.0, "2": 62.5, "3": 58.0}


def _logic(race_no, delta=None, raw=RAW, reason=""):
    horses = {}
    for i, (n, score) in enumerate(raw.items()):
        d = None if delta is None else delta * (i - 1)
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
    state = SimpleNamespace(folder=folder, cloud=[], scores=[], mode="ok", rc=0, alerts=[])

    def group(cmd, *, timeout, **_):
        state.cloud.append((cmd, timeout))
        if state.rc == 0:
            (folder / model_blend.FILE_NAME).write_text("{}")
        return (0 if "--recover" in cmd else state.rc), "x"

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
            _write(path.parent, race_no, _logic(race_no, 2.0, {"1": 66.0, "2": 62.5}))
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
    assert "model_blend_delta" in table.splitlines()[0] and "60.0" in table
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
    near = int(dt.datetime.now(dt.timezone.utc).timestamp()) + 900
    (board.folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Randwick", "races": {"1": near, "2": near + 60}, "abandoned": []}))
    folder = board.folder.rename(board.folder.with_name(f"{dt.datetime.fromtimestamp(near, dt.timezone.utc).astimezone(paper.SYDNEY).date()} Randwick Race 1-2"))
    assert S._blend_budget(folder, [1, 2], 0, "morning") <= 300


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


def test_scheduler_blends_before_sealing_and_after_morning_rescore():
    source = Path(S.__file__).read_text()
    evening = source[source.index("def step_analyse_next_day"):source.index("def rotate_for_fairness")]
    assert evening.index("step_model_blend(runlog, folder)") < evening.index("on_complete(folder)")
    morning = source[source.index("def refresh_one_meeting"):]
    assert morning.index("_merge_meeting_scoring_csv(folder") < morning.index("step_model_blend(runlog, folder, updated_races)") < morning.index("diff_top_picks(picks_before")
