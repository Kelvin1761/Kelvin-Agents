"""澳洲混合排名排程層（K187 收據式）：攞預測、逐場寫收據、時間上限、發佈閘、撤回。雲端用假嘅。

舊版嘅重評、暫存、回滾、AST 次序測試已經刪走（設計 §8「刪除」）：收據式冇呢啲機制。
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
SHARED_TESTS = HERE.parents[2] / "shared_racing" / "tests"
for item in (HERE.parent, HERE, SHARED_TESTS):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))
import au_daily_schedule as S  # noqa: E402
import au_model_blend_live as live  # noqa: E402
import au_tabicl_paper as paper  # noqa: E402
import colab_queue  # noqa: E402
import blend_fixture as X  # noqa: E402
from blend_fixture import R  # noqa: E402
from test_au_tabicl_paper import _digest, _make_au_meeting, _make_frozen_env  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
DAY = (NOW + dt.timedelta(days=2)).date().isoformat()
START = int(dt.datetime.fromisoformat(f"{DAY}T03:00:00+00:00").timestamp())


class Log:
    def __init__(self, mode="evening"):
        self.data, self.steps, self.warnings, self.errors = {"mode": mode}, [], [], []
        self._refresh_attempts = set()

    def step(self, name, status, **detail):
        self.steps.append((name, status, detail))

    def warn(self, text):
        self.warnings.append(text)

    def error(self, step, text):
        self.errors.append((step, text))


# ── 攞預測（au_model_blend_live）────────────────────────────────────────────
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


def test_refresh_writes_a_prediction_the_receipt_builder_accepts_and_reuses_it(card):
    before = card.path.read_bytes()
    assert _refresh(card) == "updated"
    doc = json.loads((card.meeting / R.PREDICTION_FILE).read_text())
    assert doc["seal"] == R.seal(doc) and doc["date"] == DAY and set(doc["races"]) == {"1"}
    assert doc["model"] == live._model()
    receipt = R.build(json.loads(card.path.read_text()), doc, 1, NOW + dt.timedelta(minutes=1), meeting=card.meeting.name)
    assert R.verify(receipt, json.loads(card.path.read_text()), 1)[1] == ""
    assert card.path.read_bytes() == before                     # 攞預測唔會郁引擎檔
    assert _refresh(card) == "unchanged" and len(card.calls) == 1


def test_fingerprints_come_from_the_prepared_snapshot_not_the_latest_logic(card, tmp_path):
    prep = tmp_path / "prep"
    prep.mkdir()
    manifest = live._prepare(card.meeting, prep, lambda: NOW)
    info = next(iter(manifest["races"].values()))
    original = json.loads(card.path.read_text())
    logic = json.loads(card.path.read_text())
    logic["horses"]["2"]["jockey"] = "Changed"
    card.path.write_text(json.dumps(logic))
    preds = {rid: {n: {"p_win": .2} for n in i["engine_raw"]} for rid, i in manifest["races"].items()}
    doc = live.build(manifest, preds, card.meeting, NOW)
    assert doc["races"]["1"]["horses"]["2"]["fingerprint"] == R.fingerprint(original["horses"]["2"])
    with pytest.raises(ValueError):                              # 寫收據時用而家 Logic 對：對唔上就唔寫
        R.build(logic, doc, 1, NOW + dt.timedelta(minutes=1), meeting=card.meeting.name)
    with pytest.raises(ValueError):
        live._fingerprints({**info, "logic_sha256": "0" * 64})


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
    target = card.meeting / R.PREDICTION_FILE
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
    return set(json.loads((card.meeting / R.PREDICTION_FILE).read_text())["races"])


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


def test_incomplete_card_in_one_race_does_not_rerun_the_cloud(card):
    _add_race(card, 2, dt.datetime.fromtimestamp(START, dt.timezone.utc) + dt.timedelta(hours=1), trainer="")
    assert _refresh(card) == "updated" and _races(card) == {"1"}
    assert _refresh(card) == "unchanged" and len(card.calls) == 1
    path = card.meeting / "Race_2_Logic.json"
    logic = json.loads(path.read_text())
    for h in logic["horses"].values():
        h["trainer"] = "T"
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


# ── 逐場寫收據（step_model_blend）──────────────────────────────────────────
@pytest.fixture
def board(tmp_path, monkeypatch):
    folder = tmp_path / f"{DAY} Randwick Race 1-2"
    folder.mkdir()
    starts = {"1": START, "2": START + 2400}
    (folder / "Race_Start_Times.json").write_text(json.dumps({"venue": "Randwick", "races": starts, "abandoned": []}))
    for r in (1, 2):
        lg = X.logic(r)
        X.write_race(folder, lg, analysis=X.rank_table(lg))
    (folder / "Meeting_Auto_Scoring.csv").write_text(X.scoring_csv(X.logic(1)))
    state = SimpleNamespace(folder=folder, cloud=[], rc=0, recover_rc=0, alerts=[], tamper=False)

    def group(cmd, *, timeout, **_):
        state.cloud.append((cmd, timeout))
        if "--recover" in cmd:
            return state.recover_rc, "x"
        if state.rc == 0:
            asked = [int(cmd[i + 1]) for i, x in enumerate(cmd) if x == "--race"]
            logics = {r: json.loads((folder / f"Race_{r}_Logic.json").read_text()) for r in asked}
            if state.tamper and 2 in logics:
                logics[2]["horses"]["2"]["jockey"] = "Someone Else"      # 預測時嘅卡同而家唔同
            pred = X.prediction(folder.name, logics, generated=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1),
                                start={r: dt.datetime.fromtimestamp(starts[str(r)], dt.timezone.utc) for r in asked})
            (folder / R.PREDICTION_FILE).write_text(json.dumps(pred))
        return state.rc, "x"

    monkeypatch.setattr(paper, "_run_group", group)
    monkeypatch.setattr(S, "alert_now", lambda _log, text: state.alerts.append(text))
    monkeypatch.setenv(S.MODEL_BLEND_LIVE_ENV, "1")
    return state


def _engine_bytes(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()
            if p.is_file() and not p.name.endswith("_Blend_Receipt.json") and p.name != R.PREDICTION_FILE}


@pytest.mark.parametrize("mode", ["off", "evening-analyse"])
def test_switch_off_returns_before_any_io(board, monkeypatch, mode):
    if mode == "off":
        monkeypatch.delenv(S.MODEL_BLEND_LIVE_ENV)
    log = Log(mode if mode != "off" else "evening")
    def forbidden(*_a, **_k):
        raise AssertionError("關掣時唔准有任何 IO")
    for name in ("stored_race_state", "_race_is_future", "_blend_runner_count", "_blend_open", "_blend_meeting"):
        monkeypatch.setattr(S, name, forbidden)
    monkeypatch.setattr(R, "official", forbidden)
    monkeypatch.setattr(R, "write_atomic", forbidden)
    monkeypatch.setattr(os, "replace", forbidden)
    data = dict(log.data)
    assert S.step_model_blend(log, board.folder) == []
    assert log.steps == [] and log.warnings == [] and log.data == data and not board.cloud


def test_receipts_are_written_once_and_engine_files_never_change(board):
    before, log = _engine_bytes(board.folder), Log()
    assert S.step_model_blend(log, board.folder) == [1, 2]
    assert _engine_bytes(board.folder) == before                 # Logic、Analysis、逐場／總表 CSV 一個 byte 都唔變
    assert set(R.officials(board.folder)) == {1, 2}
    name, status, detail = log.steps[-1]
    assert (name, status, detail["used"], detail["wanted"]) == ("model-blend", "ok", [1, 2], [1, 2])
    assert detail["result"] == "written_2_of_2"
    assert S.step_model_blend(log, board.folder) == [] and len(board.cloud) == 1   # 已有有效收據：唔再攞


def test_write_failure_on_one_race_leaves_valid_or_nothing_and_report_matches_disk(board, monkeypatch):
    real = R.write_atomic

    def flaky(folder, receipt):
        if receipt["race"] == "2":
            raise OSError("disk full")
        return real(folder, receipt)
    monkeypatch.setattr(R, "write_atomic", flaky)
    log = Log()
    assert S.step_model_blend(log, board.folder) == [1]
    assert not (board.folder / R.receipt_name(2)).exists() and R.official(board.folder, 1)
    assert log.steps[-1][1] == "partial" and log.steps[-1][2]["used"] == [1]
    assert log.data["model_blend"]["meetings"][board.folder.name]["used"] == [1]


def test_stale_prediction_writes_no_receipt(board):
    board.tamper = True
    log = Log()
    assert S.step_model_blend(log, board.folder) == [1]
    assert not (board.folder / R.receipt_name(2)).exists()
    assert any("R2" in w for w in log.warnings)


def test_rescore_makes_old_receipt_stale_and_next_run_rewrites_it(board):
    S.step_model_blend(Log(), board.folder)
    path = board.folder / "Race_1_Logic.json"
    logic = json.loads(path.read_text())
    logic["horses"]["2"]["python_auto"]["ability_score"] = 63.0
    X.write_race(board.folder, logic)
    assert (board.folder / R.receipt_name(1)).exists() and R.check(board.folder, 1) == (None, "stale_engine")
    log = Log("morning")
    assert S.step_model_blend(log, board.folder, [1]) == [1]
    assert board.cloud[-1][0][-2:] == ["--race", "1"]
    assert R.official(board.folder, 1).engine["2"] == 63.0


def test_race_started_before_the_write_is_skipped(board, monkeypatch):
    real = S._race_is_future

    def future(folder, race):
        if race == 2 and (board.folder / R.PREDICTION_FILE).exists():
            return False                                          # 攞完預測先發現開咗跑
        return real(folder, race)
    monkeypatch.setattr(S, "_race_is_future", future)
    assert S.step_model_blend(Log(), board.folder) == [1]
    assert not (board.folder / R.receipt_name(2)).exists()


def test_cloud_down_after_two_failures(board):
    board.rc, log = 1, Log()
    for _ in range(3):
        S.step_model_blend(log, board.folder)
    assert len(board.cloud) == S.BLEND_MAX_CLOUD_FAILS
    assert log.data["model_blend"]["meetings"][board.folder.name]["result"] == "cloud_down"
    assert not R.has_receipts(board.folder)


@pytest.mark.parametrize("rc,recover_rc", [(124, live.UNVERIFIED_EXIT), (-9, live.UNVERIFIED_EXIT), (live.UNVERIFIED_EXIT, 0)])
def test_unverified_cloud_stop_alerts_and_blocks_this_run(board, rc, recover_rc):
    board.rc, board.recover_rc, log = rc, recover_rc, Log()
    assert S.step_model_blend(log, board.folder) == []
    calls = len(board.cloud)
    assert len(board.alerts) == 1 and "未能核實雲端機已經停" in board.alerts[0]
    board.rc = 0
    assert S.step_model_blend(log, board.folder) == [] and len(board.cloud) == calls and len(board.alerts) == 1


def test_no_cloud_job_without_enough_time_left(board):
    log = Log("morning")
    log.data["model_blend"] = {"seconds": S.BLEND_TOTAL_DEFAULT - S.BLEND_CLOUD_SECONDS + 1, "cloud_fails": 0, "meetings": {}}
    assert S.step_model_blend(log, board.folder) == [] and not board.cloud
    assert log.steps[-1][2]["result"] == "no_time"


def test_cloud_limits_fit_inside_the_outer_kill():
    assert live.JOB_TIMEOUT + 60 + live.CAPACITY_WAIT < S.BLEND_CLOUD_SECONDS      # exec 本身多畀 60 秒


def test_notify_lists_races_left_on_the_original_model(board):
    board.rc, log = 1, Log()
    S.step_model_blend(log, board.folder)
    S.notify_model_blend(log)
    assert len(board.alerts) == 1 and "R1、2 照原有模型" in board.alerts[0]


# ── 封存範圍同發佈閘（由磁碟推導）──────────────────────────────────────────
def test_receipts_are_inside_both_evidence_scopes():
    assert "Race_*_Blend_Receipt.json" in S.AU_EVIDENCE_PATTERNS
    assert "Race_3_Blend_Receipt.json" in S._au_race_evidence_patterns(3)


def _seal(folder, names, *, scope=None, stamp="20991231T000000.000000+0000-aaaaaaaaaaaa"):
    snap = folder / "_prediction_snapshots" / stamp
    snap.mkdir(parents=True)
    files = []
    for name in names:
        (snap / name).write_bytes((folder / name).read_bytes())
        files.append({"name": name, "sha256": hashlib.sha256((folder / name).read_bytes()).hexdigest()})
    if scope is not None:
        (snap / "Race_Snapshot_Scope.json").write_text(json.dumps({"scope": "per_race", "race": scope}))
        files.append({"name": "Race_Snapshot_Scope.json",
                      "sha256": hashlib.sha256((snap / "Race_Snapshot_Scope.json").read_bytes()).hexdigest()})
    created = dt.datetime.strptime(stamp.rsplit("-", 1)[0], "%Y%m%dT%H%M%S.%f%z").isoformat()
    (snap / "manifest.json").write_text(json.dumps({"created_at": created, "files": files}))
    return snap


def test_publish_gate_is_derived_from_disk(board, monkeypatch):
    monkeypatch.setattr(S, "race_numbers", lambda folder: [1, 2])
    assert S._unsealed_blend_receipts([board.folder]) == {}               # 冇收據、冇快照：唔使補封
    S.step_model_blend(Log(), board.folder)
    assert S._unsealed_blend_receipts([board.folder]) == {board.folder: [1, 2]}
    sealed = []
    monkeypatch.setattr(S, "_seal_one_race_evidence", lambda _log, _folder, race, _root: sealed.append(race) or {"race": race})
    log = Log()
    assert not S._ensure_blend_receipts_sealed(log, [board.folder]) and log.errors and sealed == [1, 2]   # 補封唔成 = 唔發佈
    _seal(board.folder, ["Race_1_Logic.json", "Race_2_Logic.json", R.receipt_name(1), R.receipt_name(2)],
          stamp="20991231T000000.000000+0000-aaaaaaaaaaaa")
    assert S._unsealed_blend_receipts([board.folder]) == {}
    sealed.clear()
    assert S._ensure_blend_receipts_sealed(Log(), [board.folder]) and not sealed
    # 重評改咗純 Logic、程序喺寫新收據之前中斷：現場回落純引擎，快照仍係舊混合 → 要補封
    path = board.folder / "Race_2_Logic.json"
    raw = path.read_text()
    doc = json.loads(raw)
    next(iter(doc["horses"].values()))["python_auto"]["ability_score"] += 1
    path.write_text(json.dumps(doc))
    assert S._unsealed_blend_receipts([board.folder]) == {board.folder: [2]}
    path.write_text(raw)
    # 撤回：收據冇咗，但最新快照仲有 → 要補封
    assert live.withdraw(board.folder, [1], is_future=lambda *_a: True) == 0
    assert S._unsealed_blend_receipts([board.folder]) == {board.folder: [1]}
    # 之後補封一個淨係 R1 嘅逐場快照（冇收據）→ R1 一致；R2 仍然由舊全場快照覆蓋
    _seal(board.folder, ["Race_1_Logic.json"], scope=1, stamp="20991231T000001.000000+0000-bbbbbbbbbbbb")
    assert S._unsealed_blend_receipts([board.folder]) == {}


def test_started_races_never_need_a_seal(board, monkeypatch):
    monkeypatch.setattr(S, "race_numbers", lambda folder: [1, 2])
    S.step_model_blend(Log(), board.folder)
    monkeypatch.setattr(S, "_race_is_future", lambda *_a: False)
    assert S._unsealed_blend_receipts([board.folder]) == {}


def test_withdraw_refuses_started_races_and_keeps_their_receipt(board):
    S.step_model_blend(Log(), board.folder)
    assert live.withdraw(board.folder, [2], is_future=lambda *_a: False) == live.LOCAL_EXIT
    assert R.official(board.folder, 2) is not None
    assert live.main([str(board.folder), "--withdraw", "1"]) in (0, live.LOCAL_EXIT)


def test_top_picks_snapshot_follows_receipt_while_analysis_stays_pure(board):
    before = S.top_picks_snapshot(board.folder)
    assert [n for _r, n, _nm in before[1]] == [1, 2, 3]
    S.step_model_blend(Log(), board.folder)
    after = S.top_picks_snapshot(board.folder)
    assert [n for _r, n, _nm in after[1]] == [4, 3, 2]
    assert "| 1 | 1 | H1 |" in (board.folder / "Race_1_Auto_Analysis.md").read_text()


def test_frozen_publication_copy_is_checked_against_its_own_snapshot(board, monkeypatch, tmp_path):
    """晚更逐批發佈：凍結副本冇快照資料夾，唔可以當漏封喺副本補封（副本遲啲會清走）。"""
    monkeypatch.setattr(S, "race_numbers", lambda folder: [1, 2])
    S.step_model_blend(Log(), board.folder)
    names = ["Race_1_Logic.json", "Race_2_Logic.json", R.receipt_name(1), R.receipt_name(2)]
    snap = _seal(board.folder, names)
    copy_dir = tmp_path / "spool" / board.folder.name
    copy_dir.mkdir(parents=True)
    for name in names:
        (copy_dir / name).write_bytes((snap / name).read_bytes())
    monkeypatch.setattr(S, "_seal_one_race_evidence", lambda *_a: pytest.fail("唔准喺副本補封"))
    log = Log()
    log._publication_evidence = {copy_dir: snap}
    assert S._ensure_blend_receipts_sealed(log, [copy_dir])
    (copy_dir / R.receipt_name(2)).unlink()
    assert not S._ensure_blend_receipts_sealed(log, [copy_dir]) and log.errors


def test_seal_that_crosses_the_start_does_not_open_the_gate(board, monkeypatch):
    monkeypatch.setattr(S, "race_numbers", lambda folder: [1, 2])
    S.step_model_blend(Log(), board.folder)

    def crossed(*_a):
        monkeypatch.setattr(S, "_race_is_future", lambda *_b: False)

    monkeypatch.setattr(S, "_seal_one_race_evidence", crossed)
    log = Log()
    assert not S._ensure_blend_receipts_sealed(log, [board.folder]) and log.errors


def test_ranking_moves_use_published_before_and_last_after(board):
    """早更：已發佈 A → 重評純引擎 B → 混合 C。摘要一定係 A→C；同場兩條記錄只報一次。"""
    log = Log(mode="morning")
    log.data["races_added"] = []
    log.data["analysis_changes"] = [{"meeting": board.folder.name, "ranking_moved": ["舊"]}, {"meeting": board.folder.name, "ranking_moved": []}]
    published = {race: list(reversed(picks)) for race, picks in S.top_picks_snapshot(board.folder).items()}
    log._picks_before = {board.folder: published}
    S.step_model_blend(log, board.folder)
    assert log._picks_before[board.folder] is published                  # 寫收據唔可以蓋走已發佈排名
    S._settle_ranking_moves(log)
    first, last = log.data["analysis_changes"]
    assert first["ranking_moved"] == [] and last["ranking_moved"] == S.diff_top_picks(published, S.top_picks_snapshot(board.folder)) != []


def test_refresh_records_published_picks_before_rescoring_and_blending():
    import inspect
    source = inspect.getsource(S.refresh_one_meeting)
    kept = source.index('"_picks_before"')
    assert kept < source.index("_rescore_races_isolated(") and kept < source.index("step_model_blend(")


def test_refresh_blend_respects_other_races_in_same_meeting(board, monkeypatch):
    original = S._sealed_race_start_times
    def timetable(folder, now):
        data = json.loads(original(folder, now))
        data['races']['2'] = (now + dt.timedelta(minutes=5)).isoformat()
        return json.dumps(data).encode()
    monkeypatch.setattr(S, '_sealed_race_start_times', timetable)
    log = Log('morning')
    assert S.step_model_blend(log, board.folder, [1]) == []
    assert not board.cloud

def test_day_timetable_blocks_uncreated_meeting(tmp_path, monkeypatch):
    today = dt.datetime.now(S.ZoneInfo(S.TIMEZONE)).date().isoformat()
    folder = tmp_path / f'{today} Randwick Race 1-1'
    log = Log('morning')
    log._day_starts = {today: [dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)]}
    monkeypatch.setattr(S, '_blend_budget', lambda *a: 600)
    cloud = []
    monkeypatch.setattr(S, '_blend_fetch', lambda *a: cloud.append(True) or 'no_prediction')
    assert S._blend_meeting(log, folder, [1], {'seconds': 0, 'cloud_fails': 0}, [1]) == 'no_time'
    assert not cloud


@pytest.mark.parametrize('seconds,expected', [(0, 'no_time'), (300, 'no_time'), (1170, 'no_time'), (1260, 'no_prediction'), (-60, 'no_prediction')])
def test_day_timetable_boundaries_and_rerun(tmp_path, monkeypatch, seconds, expected):
    today = dt.datetime.now(S.ZoneInfo(S.TIMEZONE)).date().isoformat()
    folder = tmp_path / f'{today} Randwick Race 1-1'
    log = Log('morning')
    log._day_starts = {today: [dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)]}
    monkeypatch.setattr(S, '_blend_budget', lambda *a: 600)
    monkeypatch.setattr(S, '_blend_fetch', lambda *a: 'no_prediction')
    book = {'seconds': 0, 'cloud_fails': 0}
    # Freeze the comparison to avoid elapsed fractions at the exact boundaries.
    now = dt.datetime.now(dt.timezone.utc)
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    monkeypatch.setattr(S, 'datetime', Clock)
    log._day_starts[today] = [now + dt.timedelta(seconds=seconds)]
    assert S._blend_meeting(log, folder, [1], book, [1]) == expected
    assert S._blend_meeting(log, folder, [1], book, [1]) == expected


def test_timetable_failure_cached_and_tomorrow_skips_it(tmp_path, monkeypatch):
    today = dt.datetime.now(S.ZoneInfo(S.TIMEZONE)).date()
    calls = []
    def failed(log, day):
        calls.append(day)
        log._day_starts[day] = None
    monkeypatch.setattr(S, 'api_day_meetings', failed)
    monkeypatch.setattr(S, '_blend_budget', lambda *a: 600)
    monkeypatch.setattr(S, '_blend_fetch', lambda *a: 'no_prediction')
    log = Log('morning')
    book = {'seconds': 0, 'cloud_fails': 0}
    folder = tmp_path / f'{today} Randwick Race 1-1'
    assert S._blend_meeting(log, folder, [1], book, [1]) == 'no_time'
    assert S._blend_meeting(log, folder, [1], book, [1]) == 'no_time'
    assert calls == [today.isoformat()]
    tomorrow = tmp_path / f'{today + dt.timedelta(days=1)} Randwick Race 1-1'
    assert S._blend_meeting(log, tomorrow, [1], book, [1]) == 'no_prediction'
    assert len(calls) == 1


@pytest.mark.parametrize('bad', [None, 'bad', 0])
def test_allracing_invalid_time_invalidates_whole_day(monkeypatch, bad):
    from claw_sportsbet_form import SportsbetFormFetcher
    now = dt.datetime.now(dt.timezone.utc)
    def meeting(name, start):
        return {'name': name, 'regionName': 'Australia', 'events': [{'startTime': start}]}
    payload = {'dates': [{'sections': [{'raceType': 'horse', 'meetings': [meeting('Randwick', int(now.timestamp()) + 3600), meeting('Newcastle', bad)]}]}]}
    monkeypatch.setattr(SportsbetFormFetcher, '__init__', lambda self, **kw: setattr(self, 'session', SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: payload))))
    log = Log('morning')
    day = now.date().isoformat()
    assert S.api_day_meetings(log, day) == ['Newcastle', 'Randwick']
    assert log._day_starts[day] is None
    payload['dates'][0]['sections'][0]['meetings'][1]['events'][0]['startTime'] = int(now.timestamp()) + 300
    S.api_day_meetings(log, day)
    assert len(log._day_starts[day]) == 2


@pytest.mark.parametrize('entry', ['refresh', 'fill'])
def test_both_morning_entries_block_uncreated_meeting(board, tmp_path, monkeypatch, entry):
    today = dt.datetime.now(S.ZoneInfo(S.TIMEZONE)).date()
    monkeypatch.setattr(S, 'meeting_day', lambda folder: today)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda day, venue: board.folder if venue == 'Randwick' else None)
    monkeypatch.setattr(S, 'record_race_start_times', lambda *a: True)
    monkeypatch.setattr(S, 'notify_model_blend', lambda *a: None)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    def timetable(log, day):
        log._day_starts[day] = [dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)]
        return ['Randwick', 'Newcastle']
    monkeypatch.setattr(S, 'api_day_meetings', timetable)
    log = S.RunLog('morning', today, tmp_path / 'run.json', notify=False)
    if entry == 'refresh':
        monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date=today.isoformat(), venue='Randwick', key='Randwick')])
        def refresh(log, folder, api):
            S.step_model_blend(log, folder)
            log.meeting(folder.name, 'unchanged')
            return False
        monkeypatch.setattr(S, 'refresh_one_meeting', refresh)
        S.step_refresh_active(log, today)
    else:
        monkeypatch.setattr(S, 'analyse_one_meeting', lambda *a, **k: (board.folder, True, True))
        discovered = {'target': today.isoformat(), 'planned': [{'venue': 'Randwick', 'races': []}, {'venue': 'Newcastle', 'races': []}], 'first_starts': {}, 'race_starts': {}}
        S.step_analyse_next_day(log, today, discovered=discovered, only_venues={'Randwick'})
    assert not board.cloud
    assert log.data['model_blend']['meetings'][board.folder.name]['result'] == 'no_time'


def test_experiment_judge_skipped_market_is_fail(tmp_path, monkeypatch, capsys):
    import runpy
    import pandas as pd
    metric = {'mean': 0.01, 'ci_low': 0.001, 'ci_high': 0.02}
    comparison = {key: metric for key in ('delta_ll', 'delta_champion', 'delta_top2_any_hit', 'delta_good_positional', 'delta_gold')}
    result = {'comparisons': {'mix_vs_engine': comparison}, 'au_v2_guardrail_check': {'auc_guardrail_passed': True, 'gold_pp_gt_threshold': True, 'good_pp_gt_threshold': True, 'all_pairwise_auc_delta': metric}, 'market_sp': {'gap_change_m3_exact': {'skipped': True}}, 'proposal_check': {'proposal_pass': True}, 'scored_races': 1, 'scored_days': 1, 'null_test': {'p_value': 0.1}, 'top3_logloss': {'comparisons_cand_minus_engine': {'mix_top3_cal_vs_engine_cal': metric}}}
    monkeypatch.setitem(sys.modules, 'evaluate', SimpleNamespace(evaluate_predictions=lambda *a: result))
    monkeypatch.setitem(sys.modules, 'controls', SimpleNamespace(run_controls=lambda *a: {}))
    monkeypatch.setattr(pd, 'read_csv', lambda *a: pd.DataFrame(columns=['race_id', 'horse_no', 'finish_pos', 'sp']))
    monkeypatch.setattr(sys, 'argv', ['judge.py', 'p', 'f', 'l', str(tmp_path)])
    path = HERE.parents[4] / 'docs/experiments/patches/au_mix_nos2_20261227/judge.py'
    runpy.run_path(str(path), run_name='__main__')
    output = capsys.readouterr().out
    assert '冇合資格樣本' in output and '判決：FAIL' in output
