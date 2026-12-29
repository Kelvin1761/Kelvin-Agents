"""Unit tests for AU TabICL pre-race sealed paper forward (EXP-20261222-43)."""
from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.util
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
AU_DAILY = HERE.parent
REPO = HERE.parents[4]
for _p in (
    REPO,
    REPO / ".agents/scripts",
    AU_DAILY,
    AU_DAILY.parent / "au_wong_choi_auto/scripts",
    REPO / ".agents/skills/shared_racing",
    REPO / ".agents/skills/shared_racing/scripts",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import au_daily_schedule as schedule  # noqa: E402
import au_forward_tracker as tracker  # noqa: E402
import au_tabicl_features as feat  # noqa: E402
import au_tabicl_freeze as freeze_mod  # noqa: E402
import au_tabicl_paper as paper  # noqa: E402
import au_trial_model_feed as trial_feed  # noqa: E402
import colab_job  # noqa: E402
import colab_queue  # noqa: E402
from au_racing_engine.matrix_mapper import MATRIX_KEYS  # noqa: E402
from au_racing_engine.scoring import FEATURE_KEYS  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
NOW = datetime(2026, 12, 22, 22, 45, tzinfo=SYD)
START_EPOCH = int(datetime(2026, 12, 23, 13, 0, tzinfo=SYD).timestamp())


def _load_research_module(name: str):
    path = REPO / "docs/experiments/patches/au_tabicl_20261222" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"research_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def _isolated_control_root(tmp_path, monkeypatch):
    # run_job → run_once 會讀寫帳戶機位登記檔：每個測試自己一個 control root（測試自己 setenv 會蓋過）
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "queue-control"))


def _make_au_meeting(base: Path, day: str = "2026-12-23", venue: str = "Randwick", n_horses: int = 5, start_epoch: int = START_EPOCH) -> Path:
    meeting = base / f"{day} {venue} Race 1-1"
    meeting.mkdir(parents=True, exist_ok=True)
    timetable = {
        "source": "sportsbet-allracing",
        "venue": venue,
        "races": {"1": start_epoch},
        "abandoned": [],
    }
    (meeting / "Race_Start_Times.json").write_text(json.dumps(timetable), encoding="utf-8")
    horses = {}
    for i in range(1, n_horses + 1):
        fs = {"form_score": 0.0 if i == 1 else 60.0 + i}  # verify 0.0 preserved; others missing -> blank
        ms = {k: 60.0 + i for k in MATRIX_KEYS}
        horses[str(i)] = {
            "horse_name": f"Horse {i}",
            "barrier": str(i),
            "weight": f"{54 + i}.5",
            "win_odds": 3.5 + i,   # must be ignored
            "sp": 4.0 + i,         # must be ignored
            "finish_pos": i,       # must be ignored
            "flucs": "4.0->3.5",   # must be ignored
            "python_auto": {
                "ability_score": 70.0 - i * 1.5,
                "matrix_scores": ms,
                "feature_scores": fs,
            },
        }
    logic = {
        "race_analysis": {"race_number": 1, "date": day, "distance": "1200m"},
        "horses": horses,
        "results": [{"horse_no": 1, "pos": 1}],
    }
    (meeting / "Race_1_Logic.json").write_text(json.dumps(logic), encoding="utf-8")
    return meeting


def test_fixture_uses_safe_script_path_even_when_workspace_contains_token(tmp_path, monkeypatch):
    """I218：工作區名有「token」都唔影響測試；上傳守門本身照擋。"""
    blocked = tmp_path / "ui-tokens" / "cloud.py"
    blocked.parent.mkdir()
    blocked.write_bytes(paper.CLOUD.read_bytes())
    monkeypatch.setattr(paper, "CLOUD", blocked)
    with pytest.raises(ValueError):
        colab_job.validate_file(blocked)
    _make_frozen_env(tmp_path, monkeypatch)
    colab_job.validate_file(paper.CLOUD)


def _make_frozen_env(tmp_path: Path, monkeypatch):
    # I218：用 tmp 固定路徑嘅副本，唔受工作資料夾名影響
    cloud = tmp_path / "cloud.py"
    cloud.write_bytes(paper.CLOUD.read_bytes())
    monkeypatch.setattr(paper, "CLOUD", cloud)
    train_dir = tmp_path / "train"
    train_dir.mkdir(parents=True, exist_ok=True)
    cols = feat.feature_columns(MATRIX_KEYS, FEATURE_KEYS)
    feat_path = train_dir / "features_part_001.csv.gz"
    with gzip.open(feat_path, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for d in ("2026-08-10", "2026-09-10"):
            for i in range(1, 5):
                row = {c: 60.0 for c in cols}
                row.update({"race_id": f"{d}|Dev|1", "date": d, "horse_no": i, "horse": f"D{i}",
                            "ability": 70.0 - i, "barrier": i, "weight_kg": 56.0, "distance_m": 1200, "field_size": 4})
                w.writerow(row)
    lbl_path = train_dir / "train_labels.csv.gz"
    with gzip.open(lbl_path, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["race_id", "horse_no", "finish_pos"])
        w.writeheader()
        for d in ("2026-08-10", "2026-09-10"):
            for i in range(1, 5):
                w.writerow({"race_id": f"{d}|Dev|1", "horse_no": i, "finish_pos": i})
    frozen = {
        "experiment": "EXP-20261222-43",
        "version": 1,
        "frozen": True,
        "dev_period": ["2026-08-05", "2026-11-23"],
        "engine_weight": 1.0,
        "blend_weights": [0.5, 0.5],
        "input_columns": cols,
        "training_columns": ["race_id", "horse_no", "finish_pos"],
        "model": {"name": "TabICLv2", "random_state": 20261222, "n_estimators": 2},
        "training_sha256": {
            "features_part_001.csv.gz": _digest(feat_path),
            "train_labels.csv.gz": _digest(lbl_path),
        },
        "cloud_sha256": _digest(paper.CLOUD),
    }
    res_path = tmp_path / "au_tabicl_frozen.json"
    res_path.write_text(json.dumps(frozen, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(paper, "FROZEN", res_path)
    monkeypatch.setattr(colab_job, "AU_TABICL_RESOURCE", res_path)
    monkeypatch.setattr(colab_job, "AU_TABICL_RESOURCE_SHA256", _digest(res_path))
    monkeypatch.setattr(colab_job.wongchoi_paths, "AU_RACING", tmp_path / "au_root")
    return train_dir, res_path


def test_feature_parity_and_market_fields_ignored(tmp_path):
    replay = _load_research_module("replay_features")
    run_tabicl = _load_research_module("run_tabicl")
    expected_cols = replay.feature_columns(tuple(MATRIX_KEYS), tuple(FEATURE_KEYS))
    actual_cols = feat.feature_columns(tuple(MATRIX_KEYS), tuple(FEATURE_KEYS))
    assert actual_cols == expected_cols

    meeting = _make_au_meeting(tmp_path / "au_root")
    out1 = tmp_path / "out1"
    paper.prepare([meeting], out1, clock=lambda: NOW)
    with (out1 / "prerace.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == expected_cols
        rows = list(reader)
    assert len(rows) == 5
    # 0.0 preserved; missing leaf score kept blank
    assert rows[0]["f_form_score"] == "0.0"
    assert rows[0]["f_rating_score"] == ""
    assert rows[0]["distance_m"] == "1200"
    assert rows[0]["field_size"] == "5"

    # Mutating market/odds/result fields must NOT change prerace.csv bytes
    logic_path = meeting / "Race_1_Logic.json"
    logic = json.loads(logic_path.read_text(encoding="utf-8"))
    logic["horses"]["1"].update(win_odds=999.0, sp=999.0, finish_pos=14)
    logic_path.write_text(json.dumps(logic), encoding="utf-8")
    out2 = tmp_path / "out2"
    paper.prepare([meeting], out2, clock=lambda: NOW)
    assert (out1 / "prerace.csv").read_bytes() == (out2 / "prerace.csv").read_bytes()

    # Demeaned matrix parity with run_tabicl.py
    df = pd.read_csv(out1 / "prerace.csv")
    fc = feat.check_model_feature_columns(df.columns)
    assert fc == run_tabicl.check_feature_columns(df.columns)
    np.testing.assert_allclose(
        feat.build_feature_matrix(df, fc),
        run_tabicl.build_feature_matrix(df, fc),
        equal_nan=True,
    )


@pytest.mark.parametrize("bad_col", ["odds", "win_odds", "sp", "bsp", "finish_pos", "market_rank", "result", "flucs"])
def test_forbidden_columns_rejected(bad_col):
    with pytest.raises(ValueError, match="Forbidden"):
        feat.check_forbidden_feature_columns(["race_id", "date", "ability", bad_col])


def test_upload_path_validates_and_blocks_wongchoidata(tmp_path, monkeypatch):
    train_dir, _ = _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / "au_root")
    root = tmp_path / "paper_root"
    upload_dir = tmp_path / "ext_uploads"
    upload_dir.mkdir()
    q = colab_queue.Queue(root / "queue", clock=lambda: NOW)

    with pytest.raises(ValueError, match="blocked path"):
        paper.submit([meeting], root, train_dir=train_dir, upload_dir=tmp_path / "WongChoiData/uploads", queue=q, clock=lambda: NOW)

    ident = paper.submit([meeting], root, train_dir=train_dir, upload_dir=upload_dir, queue=q, clock=lambda: NOW)
    job = q.items("pending")[0][1]
    assert job["id"] == ident
    # Both manifest and CSV must live under upload_dir and pass colab_job.validate_file!
    manifest_p = Path(job["args"]["prepare_manifest"])
    csv_p = next(Path(p) for p in job["args"]["input"] if Path(p).name == "prerace.csv")
    assert upload_dir in manifest_p.parents
    assert upload_dir in csv_p.parents
    assert colab_job.validate_file(manifest_p)[1] == manifest_p.resolve()
    assert colab_job.validate_file(csv_p)[1] == csv_p.resolve()


def test_submit_and_seal_refuse_after_start_and_seal_is_write_once(tmp_path, monkeypatch):
    train_dir, res_path = _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / "au_root")
    root = tmp_path / "paper_root"
    upload_dir = tmp_path / "ext_uploads"
    upload_dir.mkdir()
    q = colab_queue.Queue(root / "queue", clock=lambda: NOW)

    after_start = datetime.fromtimestamp(START_EPOCH + 60, timezone.utc)
    with pytest.raises(ValueError, match="already started"):
        paper.submit([meeting], root, train_dir=train_dir, upload_dir=upload_dir, queue=q, clock=lambda: after_start)

    ident = paper.submit([meeting], root, train_dir=train_dir, upload_dir=upload_dir, queue=q, clock=lambda: NOW)
    pending_path, job = q.items("pending")[0]
    attempt_dir = q.root / "results" / ident / "attempt-1"
    attempt_dir.mkdir(parents=True)
    pred_csv = attempt_dir / "pred.csv"
    pred_meta = attempt_dir / "pred_meta.json"
    rid = paper.event_id("2026-12-23", meeting.name, 1)
    with pred_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["race_id", "horse_no", "p_win", "p_top3"])
        w.writeheader()
        for i in range(1, 6):
            w.writerow({"race_id": rid, "horse_no": i, "p_win": 0.3 - i * 0.03, "p_top3": 0.7 - i * 0.05})
    frozen = json.loads(res_path.read_text(encoding="utf-8"))
    model_data = {"model": frozen["model"], "script_sha256": frozen["cloud_sha256"], "training_sha256": frozen["training_sha256"]}
    meta = {
        **model_data,
        "input_sha256": job["args"]["input_sha256"],
        "output_sha256": _digest(pred_csv),
        "model_sha256": hashlib.sha256(json.dumps(model_data, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
    }
    pred_meta.write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")
    job["attempt_serial"] = 1
    job["attempt_outputs"] = [f"/content/pred.csv:{pred_csv}", f"/content/pred_meta.json:{pred_meta}"]
    q.move(pending_path, "done", job)

    # After race start: refuse to seal!
    res_late = paper.collect(root, queue=q, clock=lambda: after_start)
    assert res_late[0][2] == "race already started"
    assert not list((root / "seals").rglob("*.json"))

    # Logic changed after submission: never seal old predictions against new inputs.
    logic_path = meeting / "Race_1_Logic.json"
    original = logic_path.read_bytes()
    logic_path.write_bytes(original + b" ")
    changed = paper.collect(root, queue=q, clock=lambda: NOW)
    assert changed[0][2] == "logic_changed_before_seal"
    assert not list((root / "seals").rglob("*.json"))
    missed = json.loads((root / "missed/2026-12-23.json").read_text())
    assert any(x["reason"] == "logic_changed_before_seal" for x in missed["missed"])
    logic_path.write_bytes(original)

    # A newly advanced start must be checked just before publication.
    timetable = meeting / 'Race_Start_Times.json'
    original_times = timetable.read_bytes()
    advanced = json.loads(original_times)
    advanced['races']['1'] = int(NOW.timestamp()) - 1
    timetable.write_text(json.dumps(advanced))
    assert 'race already started' in paper.collect(root, queue=q, clock=lambda: NOW)[0][2]
    assert not list((root / 'seals').rglob('*.json'))
    timetable.write_bytes(original_times)

    # Before race start: seals once; subsequent write_once refuses overwrite
    res_ok = paper.collect(root, queue=q, clock=lambda: NOW)
    assert res_ok[0][2] == "sealed"
    seal_path = next((root / "seals").rglob("*.json"))
    orig_bytes = seal_path.read_bytes()
    assert paper.write_once(seal_path, {"tampered": True}) is False
    assert seal_path.read_bytes() == orig_bytes


def test_withdrawals_renormalize_symmetrically():
    seal = {"horses": {
        "1": {"engine_p": 0.5, "mix_p": 0.4},
        "2": {"engine_p": 0.3, "mix_p": 0.4},
        "3": {"engine_p": 0.2, "mix_p": 0.2},
    }}
    rem = paper.remove_withdrawals(seal, ["1"])
    assert set(rem) == {"2", "3"}
    assert math.isclose(sum(h["engine_p"] for h in rem.values()), 1.0)
    assert math.isclose(sum(h["mix_p"] for h in rem.values()), 1.0)
    assert math.isclose(rem["2"]["engine_p"], 0.6)
    assert math.isclose(rem["2"]["mix_p"], 2.0 / 3.0)


def test_settle_freezes_verdict_once_and_hides_mid_trial_scores(tmp_path, monkeypatch):
    # Only synthetic seals and synthetic fixture positions are used.
    from collections import Counter
    def eligible(root, results_csv=None):
        with results_csv.open(newline="") as f:
            rows = list(csv.DictReader(f))
        keys = {(r["Date"], int(r["Race"])) for r in rows}
        races = []
        for seal in paper._load_seals(root):
            if (seal["date"], seal["race_no"]) in keys:
                races.append({"race_id": seal["race_id"], "date": seal["date"],
                              "horses": seal["horses"], "pos_map": {str(i): i for i in range(1, 5)},
                              "sp_map": {str(i): float(i + 2) for i in range(1, 5)}})
        return races, Counter()
    monkeypatch.setattr(paper, "_collect_eligible", eligible)
    monkeypatch.setattr(paper, "TARGET_RACES", 4)
    monkeypatch.setattr(paper, "TARGET_DAYS", 2)
    root = tmp_path / "paper_root"
    results_csv = tmp_path / "results.csv"
    rows = []
    for day, rno in (("2026-12-23", 1), ("2026-12-23", 2), ("2026-12-24", 1), ("2026-12-24", 2)):
        rid = f"{day}|{day} Randwick Race 1-2|{rno}"
        seal = {
            "schema": "au-tabicl-seal/v1",
            "experiment": "EXP-20261222-43",
            "race_id": rid,
            "date": day,
            "meeting": f"{day} Randwick Race 1-2",
            "race_no": rno,
            "start_utc": f"{day}T02:00:00+00:00",
            "sealed_at": f"{day}T00:00:00+00:00",
            "horses": {
                str(i): {
                    "horse_name": f"H{i}",
                    "ability": 70.0 - i,
                    "engine_p": [0.25, 0.25, 0.25, 0.25][i - 1],
                    "mix_p": [0.55, 0.20, 0.15, 0.10][i - 1],
                    "tabicl_p_win": [0.5, 0.2, 0.2, 0.1][i - 1],
                    "tabicl_p_top3": [0.8, 0.6, 0.5, 0.3][i - 1],
                }
                for i in range(1, 5)
            },
        }
        paper.write_once(root / "seals" / day / paper.safe_seal_name(rid), seal)
        for i in range(1, 5):
            rows.append({"Date": day, "Track": "Randwick", "Race": rno, "Horse": f"H{i}", "Pos": i, "SP": 2.0 + i})

    # Write only first 3 races -> below gate (no verdict, no mid-trial metrics!)
    with results_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["Date", "Track", "Race", "Horse", "Pos", "SP"])
        w.writeheader()
        w.writerows(rows[:12])
    st_early = paper.settle(root, results_csv=results_csv, status_out=tmp_path / "status.json", clock=lambda: NOW)
    assert st_early["ready"] is False and st_early["evaluation"] is None
    assert st_early["races_collected"] == 3
    assert "delta_ll" not in json.dumps(st_early)

    # All 4 races across 2 days -> freezes verdict.json write-once
    with results_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["Date", "Track", "Race", "Horse", "Pos", "SP"])
        w.writeheader()
        w.writerows(rows)
    st_ready = paper.settle(root, results_csv=results_csv, status_out=tmp_path / "status.json", clock=lambda: NOW)
    assert st_ready["ready"] is True and st_ready["evaluation"]["verdict"] in ("PASS", "撤回", "未證實")
    verdict_path = root / "verdict.json"
    frozen_bytes = verdict_path.read_bytes()
    # Calling settle/evaluate again never overwrites verdict.json
    paper.evaluate(root, results_csv=results_csv, clock=lambda: NOW)
    assert verdict_path.read_bytes() == frozen_bytes


def test_step_au_tabicl_paper_failure_never_breaks_schedule(tmp_path, monkeypatch):
    meeting = _make_au_meeting(tmp_path / "au_root")
    runlog = schedule.RunLog("evening", datetime(2026, 12, 22).date(), tmp_path / "run.json", notify=False)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "ctrl"))
    fake_proc = SimpleNamespace(pid=43210, wait=mock.Mock(side_effect=AssertionError("must not wait")),
                                communicate=mock.Mock(side_effect=AssertionError("must not communicate")))
    popen = mock.Mock(return_value=fake_proc)
    monkeypatch.setattr(schedule.subprocess, "Popen", popen)
    ok = schedule.step_au_tabicl_paper(runlog, [meeting])
    assert ok is True
    kwargs = popen.call_args.kwargs
    cmd = popen.call_args.args[0]
    assert "supervise" in cmd
    assert kwargs["start_new_session"] is True
    assert kwargs["close_fds"] is True
    assert kwargs["stdin"] == schedule.subprocess.DEVNULL
    assert kwargs["stderr"] == schedule.subprocess.STDOUT
    assert kwargs["stdout"] is not None and kwargs["stdout"].closed
    assert any(s.get("step") == "au-tabicl-paper" and s.get("status") == "started" for s in runlog.data["steps"])

    # Launch failure must only warn and record skips, never break the schedule.
    runlog2 = schedule.RunLog("evening", datetime(2026, 12, 22).date(), tmp_path / "run2.json", notify=False)
    monkeypatch.setattr(schedule.subprocess, "Popen", mock.Mock(side_effect=OSError("spawn boom")))
    missed = mock.Mock()
    monkeypatch.setattr(schedule, "_tabicl_record_skips", missed)
    assert schedule.step_au_tabicl_paper(runlog2, [meeting]) is False
    missed.assert_called_once_with("2026-12-23", [meeting], "supervisor_launch_failed")
    assert any(s.get("step") == "au-tabicl-paper" and s.get("status") == "warning" for s in runlog2.data["steps"])
    assert any("AU TabICL" in w["message"] for w in runlog2.data.get("warnings", []))


def test_forward_tracker_registers_au_tabicl_and_pushes_once(tmp_path, monkeypatch, capsys):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    assert test.experiment == "EXP-20261222-43"
    assert test.minimum == 2000
    calls = []
    monkeypatch.setattr(paper, "settle", lambda root, status_out: {
        "races_collected": 2000, "days_collected": 40, "target_races": 2000,
        "target_days": 40, "missed_races": 1, "ready": True,
        "evaluation": {"verdict": "PASS"},
    })
    monkeypatch.setattr(tracker, "_forward_board", lambda: type("Board", (), {
        "row": staticmethod(lambda *a, **kw: {}), "publish": staticmethod(lambda *a, **kw: None)})())
    tracker.check(work_dir=tmp_path, push=lambda text: (calls.append(text), True)[1], tests=(test,))
    tracker.check(work_dir=tmp_path, push=lambda text: (calls.append(text), True)[1], tests=(test,))
    assert len(calls) == 1 and "EXP-20261222-43" in calls[0]
    assert "forward 總板寫唔到" not in capsys.readouterr().err


def test_freeze_strips_sp_and_matches_evaluate_weights(tmp_path):
    eval_mod = _load_research_module("evaluate")
    cols = feat.feature_columns(MATRIX_KEYS, FEATURE_KEYS)
    feat_path = tmp_path / "features_part_001.csv.gz"
    lbl_path = tmp_path / "labels.csv.gz"
    pred_path = tmp_path / "pred.csv"
    frows, lrows, prows = [], [], []
    for d, fold in (("2026-08-10", 0), ("2026-09-10", 1)):
        rid = f"{d}|Track|1"
        for i in range(1, 5):
            r = {c: 60.0 for c in cols}
            r.update({"race_id": rid, "date": d, "horse_no": i, "horse": f"H{i}",
                      "ability": 72.0 - i * 2.0, "barrier": i, "weight_kg": 56.0, "distance_m": 1200, "field_size": 4})
            frows.append(r)
            lrows.append({"race_id": rid, "horse_no": i, "finish_pos": i, "sp": 2.0 + i})
            prows.append({"race_id": rid, "horse_no": i, "date": d, "fold": fold,
                          "p_win": [0.45, 0.25, 0.20, 0.10][i - 1], "p_top3": [0.8, 0.6, 0.5, 0.3][i - 1]})
    pd.DataFrame(frows).to_csv(feat_path, index=False, compression="gzip")
    pd.DataFrame(lrows).to_csv(lbl_path, index=False, compression="gzip")
    pd.DataFrame(prows).to_csv(pred_path, index=False)

    train_dir = tmp_path / "ext_train"
    frozen = freeze_mod.freeze(feat_path, lbl_path, pred_path, train_dir=train_dir)
    with gzip.open(train_dir / "train_labels.csv.gz", "rt", encoding="utf-8", newline="") as f:
        assert next(csv.reader(f)) == ["race_id", "horse_no", "finish_pos"]

    df = pd.DataFrame(prows).merge(pd.DataFrame(frows)[["race_id", "horse_no", "ability"]], on=["race_id", "horse_no"])
    df = df.merge(pd.DataFrame(lrows)[["race_id", "horse_no", "finish_pos"]], on=["race_id", "horse_no"])
    df["z"] = df["ability"] / 10.0
    df["lt_win"] = eval_mod._logit(df["p_win"])
    assert math.isclose(frozen["engine_weight"], float(eval_mod.fit_weights(df, ["z"])[0]), rel_tol=1e-6)
    np.testing.assert_allclose(frozen["blend_weights"], eval_mod.fit_weights(df, ["z", "lt_win"]), rtol=1e-6)


def test_trial_feed_whitelists_and_hides_raw_scores(tmp_path):
    root = tmp_path / "paper_root"
    seal = {
        "schema": "au-tabicl-seal/v1",
        "experiment": "EXP-20261222-43",
        "race_id": "2026-12-23|2026-12-23 Randwick Race 1-1|1",
        "date": "2026-12-23",
        "meeting": "2026-12-23 Randwick Race 1-1",
        "race_no": 1,
        "start_utc": "2026-12-23T02:00:00+00:00",
        "sealed_at": "2026-12-22T12:00:00+00:00",
        "horses": {
            "1": {"horse_name": "Alpha", "ability": 75.0, "engine_p": 0.4, "mix_p": 0.5,
                  "tabicl_p_win": 0.45, "tabicl_p_top3": 0.80, "features": {"f_form_score": 80}},
            "2": {"horse_name": "Beta", "ability": 76.0, "engine_p": 0.6, "mix_p": 0.5,
                  "tabicl_p_win": 0.35, "tabicl_p_top3": 0.70, "features": {"f_form_score": 78}},
        },
    }
    paper.write_once(root / "seals/2026-12-23/2026-12-23_Randwick_Race_1-1__R1.json", seal)
    feed = trial_feed.build(root)
    assert feed["progress"]["races_sealed"] == 1
    assert feed["verdict"] is None
    h = feed["meetings"][0]["races"][0]["horses"][0]
    assert "ability" not in h and "features" not in h and "odds" not in h
    assert {"no", "name", "p_win", "p_top3", "rank_mix", "rank_engine", "rank_tabicl"} <= set(h)
    assert len(feed["meetings"][0]["races"][0]["score_key"]) == 64


def test_trial_feed_binds_the_sealed_raw_scores():
    seal = {"race_no": 1, "horses": {
        "1": {"horse_name": "Alpha", "ability": 75.0, "engine_p": .4, "mix_p": .5, "tabicl_p_win": .45, "tabicl_p_top3": .8}}}
    race = trial_feed._format_race(seal)
    assert race["score_key"] == trial_feed.score_key({1: 75.0}) != trial_feed.score_key({1: 75.0001})
    assert "ability" not in race["horses"][0]
    del seal["horses"]["1"]["ability"]
    assert trial_feed._format_race(seal)["score_key"] is None        # 封存冇原始分 = dashboard 當唔同版


def test_trial_feed_rejects_boolean_probabilities():
    values = {"engine_p": .4, "mix_p": .5, "tabicl_p_win": .45, "tabicl_p_top3": .8}
    seal = {"race_no": 1, "horses": {"1": {"horse_name": "Alpha", **values}}}
    assert trial_feed._format_race(seal) is not None
    for key in values:
        for invalid in (True, False, None):
            bad = {"race_no": 1, "horses": {"1": {"horse_name": "Alpha", **values, key: invalid}}}
            assert trial_feed._format_race(bad) is None
    for boundary in (0.0, 1.0):
        assert trial_feed._prob(boundary) == boundary
    assert trial_feed._format_race(seal) is not None


def test_structured_results_scratches_unplaced_and_mismatch():
    seal = {"horses": {str(i): {"horse_name": f"H{i}"} for i in range(1, 6)}}
    rows = [{"horse_no": i, "horse_name": f"H{i}", "placing": i} for i in range(1, 4)]
    result = {"results": rows, "scratched_horse_names": ["H5"]}
    pos, _, status = paper._match_seal_result(seal, result)
    assert status == "ok" and pos["4"] == 999999 and "5" not in pos
    rows[1]["placing"] = 1
    assert paper._match_seal_result(seal, result)[2] == "incomplete_results"
    rows[1]["placing"] = 2
    rows[0]["horse_name"] = "Unknown"
    assert paper._match_seal_result(seal, result)[2] == "roster_mismatch"


def test_split_features_preserves_header_and_rows(tmp_path):
    src = tmp_path / "source.csv.gz"
    with gzip.open(src, "wt", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "horse"])
        writer.writerows([["2026-08-10", "horse" + str(i)] for i in range(20)])
    hashes = freeze_mod.split_training_features(src, tmp_path / "parts", limit=80)
    assert len(hashes) > 1
    rows = []
    for name in sorted(hashes):
        with gzip.open(tmp_path / "parts" / name, "rt", encoding="utf-8", newline="") as f:
            content = f.read()
        assert len(content.encode()) < 80
        reader = csv.reader(content.splitlines())
        assert next(reader) == ["date", "horse"]
        rows.extend(reader)
    assert rows == [["2026-08-10", "horse" + str(i)] for i in range(20)]


def test_day_lock_blocks_simultaneous_run(tmp_path):
    import fcntl
    root = tmp_path / "paper"
    root.mkdir()
    with (root / ".run-day-2026-12-23.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = paper.run_day("2026-12-23", [], root)
    assert result["error"] == "run_already_active"


def test_prior_done_and_existing_seal_do_not_resubmit(tmp_path, monkeypatch):
    root = tmp_path / "paper"
    (root / "submissions").mkdir(parents=True)
    rid = "2026-12-23|2026-12-23 Randwick Race 1-1|1"
    (root / "submissions/j.json").write_text(json.dumps({"id": "j", "date": "2026-12-23", "races": [rid]}))
    q = SimpleNamespace(root=root / "queue", items=lambda state: [(None, {"id": "j"})] if state == "done" else [])
    monkeypatch.setattr(paper, "collect", lambda *a, **k: [("j", rid, "sealed")])
    monkeypatch.setattr(paper, "_load_seals", lambda root: [{"race_id": rid}])
    monkeypatch.setattr(paper, "submit", mock.Mock(side_effect=AssertionError("duplicate submit")))
    result = paper.run_day("2026-12-23", [_make_au_meeting(tmp_path / "au_root")], root, queue=q, clock=lambda: NOW)
    assert result["sealed"] == 1 and not result["error"]


def test_all_skips_record_each_race(tmp_path, monkeypatch):
    meeting = _make_au_meeting(tmp_path / "au_root")
    root = tmp_path / "paper"
    q = SimpleNamespace(root=root / "queue", items=lambda state: [])
    monkeypatch.setattr(paper, "collect", lambda *a, **k: [])
    monkeypatch.setattr(paper, "submit", mock.Mock(side_effect=paper.NoEligibleRaces("none", [
        {"meeting": meeting.name, "race": "1", "reason": "not_scored"}])))
    result = paper.run_day("2026-12-23", [meeting], root, queue=q, clock=lambda: NOW)
    assert result["missed"][0]["reason"] == "not_scored"
    assert json.loads((root / "missed/2026-12-23.json").read_text())["missed"][0]["race_id"].endswith("|1")


def test_archived_meeting_uses_structured_results(tmp_path, monkeypatch):
    import model_probability
    import wongchoi_paths
    from collections import Counter

    root = tmp_path / "paper"
    meeting_name = "2026-12-23 Randwick Race 1-1"
    archive = tmp_path / "racing" / "Archive" / meeting_name
    archive.mkdir(parents=True)
    result_file = archive / "Race_Results_test.json"
    result_file.write_text("{}")
    seal = {"date": "2026-12-23", "meeting": meeting_name, "race_no": 1,
            "race_id": "2026-12-23|" + meeting_name + "|1",
            "horses": {str(i): {"horse_name": f"H{i}", "engine_p": .25, "mix_p": .25}
                       for i in range(1, 5)}}
    core = SimpleNamespace(
        find_existing_results_file=lambda platform, meeting: result_file if meeting == archive else None,
        load_structured_results=lambda platform, path: {1: {"results": [
            {"horse_no": i, "horse_name": f"H{i}", "placing": i} for i in range(1, 5)]}})
    monkeypatch.setattr(model_probability, "_core", lambda: core)
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path / "racing")
    monkeypatch.setattr(paper, "_load_seals", lambda root: [seal])
    races, excluded = paper._collect_eligible(root)
    assert len(races) == 1 and excluded == Counter()
    assert races[0]["pos_map"]["1"] == 1


def test_failed_submission_retries(tmp_path, monkeypatch):
    root = tmp_path / "paper"
    meeting = _make_au_meeting(tmp_path / "au_root")
    class Queue:
        def __init__(self):
            self.root = root / "queue"
            self.attempt = 0
        def items(self, state):
            if state == "failed" and self.attempt >= 1:
                return [(None, {"id": "a", "error": "synthetic failure"})]
            if state == "done" and self.attempt >= 2:
                return [(None, {"id": "b"})]
            return []
        def run_once(self, limit, only=None, deadline=None):
            self.attempt += 1
    q = Queue()
    submit = mock.Mock(side_effect=["a", "b"])
    monkeypatch.setattr(paper, "submit", submit)
    monkeypatch.setattr(paper, "collect", lambda *a, **k: [("b", "race", "sealed")] if q.attempt == 2 else [])
    result = paper.run_day("2026-12-23", [meeting], root, queue=q, clock=lambda: NOW)
    assert submit.call_count == 2 and result["sealed"] == 1


def test_scheduler_timeout_recovers_and_records(tmp_path, monkeypatch):
    meeting = _make_au_meeting(tmp_path / "au_root")
    root = tmp_path / "paper_root"
    runner = mock.Mock(side_effect=[(124, "TIMEOUT"), (0, "recovered")])
    state = paper.supervise("2026-12-23", [meeting], root, total_timeout=10, recover_timeout=180, runner=runner, clock=lambda: NOW)
    assert runner.call_count == 2
    assert "run-day" in runner.call_args_list[0].args[0]
    assert "recover" in runner.call_args_list[1].args[0]
    assert runner.call_args_list[1].kwargs["timeout"] == 180
    assert state["phase"] == "timeout"
    assert state["stop_verified"] is True
    assert state["finished"] is not None
    assert state["missed"] == [{"race_id": f"2026-12-23|{meeting.name}|1", "reason": "total_timeout"}]
    saved = json.loads((root / "runs/2026-12-23.json").read_text(encoding="utf-8"))
    assert saved["phase"] == "timeout" and saved["stop_verified"] is True
    missed = json.loads((root / "missed/2026-12-23.json").read_text(encoding="utf-8"))["missed"]
    assert missed[0]["race_id"].endswith("|1") and "*" not in missed[0]["race_id"]

    # If recover fails, stop_verified must be False.
    root2 = tmp_path / "paper_root2"
    runner2 = mock.Mock(side_effect=[(124, "TIMEOUT"), (3, "leaked")])
    state2 = paper.supervise("2026-12-23", [meeting], root2, total_timeout=10, recover_timeout=180, runner=runner2, clock=lambda: NOW)
    assert state2["stop_verified"] is False
    assert state2["phase"] == "timeout"


def test_review_identifiers_are_restricted_and_aliases_match(tmp_path, monkeypatch):
    _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / 'meetings')
    manifest = paper.prepare([meeting], tmp_path / 'out', clock=lambda: NOW)
    rid = next(iter(manifest['races']))
    assert rid == '2026-12-23|randwick|1'
    assert paper.event_id('2026-12-23', '2026-12-23 Mount Isa Race 1-7', 1) == paper.event_id('2026-12-23', '2026-12-23 Mt Isa Race 1-8', 1)
    with (tmp_path / 'out' / 'prerace.csv').open() as f:
        assert [r['horse'] for r in csv.DictReader(f)] == [f'h{i}' for i in range(1, 6)]
    assert manifest['races'][rid]['horses']['1'] == 'Horse 1'


def test_review_date_rules_and_symlink_rejected(tmp_path, monkeypatch):
    _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / 'meetings')
    logic = meeting / 'Race_1_Logic.json'
    doc = json.loads(logic.read_text())
    del doc['race_analysis']['date']
    logic.write_text(json.dumps(doc))
    paper.prepare([meeting], tmp_path / 'out', clock=lambda: NOW)   # 真 AU Logic 冇日期欄：靠官方時間表
    doc['race_analysis']['date'] = '2026-01-01'
    logic.write_text(json.dumps(doc))
    with pytest.raises(paper.NoEligibleRaces):   # 有寫日期就一定要吻合
        paper.prepare([meeting], tmp_path / 'out1', clock=lambda: NOW)
    logic.unlink()
    logic.symlink_to(meeting / 'Race_Start_Times.json')
    with pytest.raises(ValueError, match='symlink'):
        paper.prepare([meeting], tmp_path / 'out2', clock=lambda: NOW)
    timetable = meeting / 'Race_Start_Times.json'
    saved = meeting / 'saved.json'
    timetable.rename(saved)
    timetable.symlink_to(saved)
    with pytest.raises(ValueError, match='symlink'):
        paper.prepare([meeting], tmp_path / 'out3', clock=lambda: NOW)


def test_review_incomplete_results_and_nonwinner_tie():
    seal = {'horses': {str(i): {'horse_name': f'H{i}'} for i in range(1, 7)}}
    rows = [{'horse_no': i, 'horse_name': f'H{i}', 'placing': p} for i, p in enumerate([1, 2, 2, 4, 5], 1)]
    assert paper._match_seal_result(seal, {'results': rows})[2] == 'ok'
    assert paper._match_seal_result(seal, {'results': rows[:1]})[2] == 'incomplete_results'
    rows[1]['placing'] = 1
    assert paper._match_seal_result(seal, {'results': rows})[2] == 'incomplete_results'


def test_review_frozen_verdict_stops_collect_and_preserves_counts(tmp_path, monkeypatch):
    root = tmp_path / 'paper'
    root.mkdir()
    (root / 'verdict.json').write_text(json.dumps({'races': 2000, 'days': 40}))
    monkeypatch.setattr(paper, '_collect_eligible', lambda *a, **k: ([], paper.Counter()))
    assert paper.collect(root) == []
    with pytest.raises(ValueError, match='verdict_frozen'):
        paper.submit([], root)
    status = paper.settle(root)
    assert (status['races_collected'], status['days_collected']) == (2000, 40)


def test_review_missed_unique_and_sealed_removed(tmp_path):
    rid = '2026-12-23|randwick|1'
    paper._record_missed(tmp_path, '2026-12-23', [{'race_id': rid, 'reason': 'a'}, {'race_id': rid, 'reason': 'b'}])
    assert paper._count_missed(tmp_path) == 1
    paper.write_atomic(tmp_path / 'seals' / '2026-12-23' / 'r.json', {'schema': 'au-tabicl-seal/v1', 'race_id': rid})
    assert paper._count_missed(tmp_path) == 0


def test_review_runner_receives_local_bin_path(monkeypatch):
    proc = SimpleNamespace(pid=12345, returncode=0, communicate=lambda **kw: ('ok', ''))
    popen = mock.Mock(return_value=proc)
    monkeypatch.setattr(paper.subprocess, 'Popen', popen)
    monkeypatch.setattr(paper.os, 'killpg', lambda *a: None)
    monkeypatch.setenv('PATH', '/usr/bin:/bin')
    assert paper._run_group(['fake'], timeout=1) == (0, 'ok')
    assert str(Path.home() / '.local/bin') in popen.call_args.kwargs['env']['PATH'].split(':')


def test_supervise_kills_grandchild_and_blocks_duplicate(tmp_path):
    import fcntl
    import time

    root = tmp_path / "paper_root"
    marker = tmp_path / "survived"
    child = (
        "import signal,time,pathlib; signal.signal(signal.SIGTERM,signal.SIG_IGN); "
        f"time.sleep(1.2); pathlib.Path({str(marker)!r}).write_text('alive')"
    )
    parent = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(30)"
    rc, _ = paper._run_group([sys.executable, "-c", parent], timeout=0.3, kill_wait=0.3)
    assert rc == 124
    time.sleep(1.4)
    assert not marker.exists()

    # Duplicate supervisor for the same day must not overwrite active state.
    root.mkdir(parents=True, exist_ok=True)
    active_state = {"date": "2026-12-23", "phase": "running", "pid": 99999, "finished": None, "stop_verified": None, "error": ""}
    paper.write_atomic(root / "runs/2026-12-23.json", active_state)
    with (root / ".supervise-2026-12-23.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = paper.supervise("2026-12-23", [], root, clock=lambda: NOW)
    assert res["error"] == "supervisor_already_active"
    assert json.loads((root / "runs/2026-12-23.json").read_text(encoding="utf-8")) == active_state


def test_step_au_tabicl_paper_does_not_inherit_lock_fd(tmp_path, monkeypatch):
    import errno
    import fcntl
    import os
    import subprocess
    import time

    meeting = _make_au_meeting(tmp_path / "au_root")
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "ctrl"))
    lock_file = tmp_path / ".au_daily_schedule.lock"
    probe_out = tmp_path / "fd_probe.json"
    real_popen = subprocess.Popen

    with lock_file.open("w") as lf:
        fd = lf.fileno()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.set_inheritable(fd, True)

        def probe_popen(_cmd, **kwargs):
            code = (
                "import errno, fcntl, json, pathlib, time; "
                f"fd = {fd}; "
                "inherited = True\n"
                "try:\n"
                "    fcntl.fcntl(fd, fcntl.F_GETFD)\n"
                "except OSError as exc:\n"
                "    inherited = exc.errno != errno.EBADF\n"
                f"pathlib.Path({str(probe_out)!r}).write_text(json.dumps({{'inherited': inherited}})); "
                "time.sleep(0.3)"
            )
            return real_popen([sys.executable, "-c", code], **kwargs)

        monkeypatch.setattr(schedule.subprocess, "Popen", probe_popen)
        runlog = schedule.RunLog("evening", datetime(2026, 12, 22).date(), tmp_path / "run.json", notify=False)
        t0 = time.monotonic()
        assert schedule.step_au_tabicl_paper(runlog, [meeting]) is True
        elapsed = time.monotonic() - t0
        assert elapsed < 0.2  # returned immediately without waiting for child
        for _ in range(40):
            if probe_out.exists():
                break
            time.sleep(0.05)
        assert probe_out.exists()
        assert json.loads(probe_out.read_text(encoding="utf-8"))["inherited"] is False


def test_check_recent_run_warns_once_and_recovers(tmp_path, monkeypatch):
    from datetime import timedelta

    root = tmp_path / "paper_root"
    run_path = root / "runs/2026-12-23.json"
    # 1. Failed + stop_verified=False -> runs recover, updates stop_verified, warns once per day.
    paper.write_atomic(run_path, {
        "date": "2026-12-23",
        "started": NOW.isoformat(),
        "pid": 123,
        "phase": "failed",
        "finished": (NOW + timedelta(minutes=5)).isoformat(),
        "sealed": 0,
        "missed": [],
        "stop_verified": False,
        "error": "boom",
    })
    rec_calls = []
    res1 = paper.check_recent_run(root, clock=lambda: NOW, recover_fn=lambda: (rec_calls.append(1), 0)[1])
    assert res1["warn"] is True and res1["recovered"] is True and len(rec_calls) == 1
    assert json.loads(run_path.read_text(encoding="utf-8"))["stop_verified"] is True
    res2 = paper.check_recent_run(root, clock=lambda: NOW, recover_fn=lambda: (rec_calls.append(2), 0)[1])
    assert res2["warn"] is False and len(rec_calls) == 1

    # 2. Stale (>60 min unfinished) -> runs recover and warns on next day.
    next_day = NOW + timedelta(days=1)
    paper.write_atomic(run_path, {
        "date": "2026-12-24",
        "started": (next_day - timedelta(minutes=65)).isoformat(),
        "pid": 456,
        "phase": "running",
        "finished": None,
        "sealed": 0,
        "missed": [],
        "stop_verified": None,
        "error": "",
    })
    res3 = paper.check_recent_run(root, clock=lambda: next_day, recover_fn=lambda: (rec_calls.append(3), 0)[1])
    assert res3["warn"] is True and any("60 分鐘" in r for r in res3["reasons"]) and len(rec_calls) == 2

    # 3. Healthy in-progress (<60 min unfinished) -> no warn, no recover.
    paper.write_atomic(run_path, {
        "date": "2026-12-25",
        "started": (next_day - timedelta(minutes=10)).isoformat(),
        "pid": 789,
        "phase": "running",
        "finished": None,
        "sealed": 0,
        "missed": [],
        "stop_verified": None,
        "error": "",
    })
    res4 = paper.check_recent_run(root, clock=lambda: next_day, recover_fn=lambda: (rec_calls.append(4), 0)[1])
    assert res4["warn"] is False and len(rec_calls) == 2

    # 4. Schedule helper writes runlog warning.
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "ctrl"))
    ctrl_root = tmp_path / "ctrl/au_tabicl_paper"
    paper.write_atomic(ctrl_root / "runs/2026-12-23.json", {
        "date": "2026-12-23",
        "started": NOW.isoformat(),
        "phase": "timeout",
        "finished": NOW.isoformat(),
        "stop_verified": True,
        "error": "total_timeout",
    })
    runlog = schedule.RunLog("morning", datetime(2026, 12, 23).date(), tmp_path / "run.json", notify=False)
    monkeypatch.setattr(schedule, "alert_now", lambda *args: True)
    schedule.step_au_tabicl_paper_health(runlog)
    assert any("AU TabICL" in w["message"] for w in runlog.data.get("warnings", []))


def test_verdict_frozen_cancels_pending_in_all_three_places(tmp_path, monkeypatch):
    train_dir, _ = _make_frozen_env(tmp_path, monkeypatch)
    meeting = _make_au_meeting(tmp_path / "au_root")
    upload_dir = tmp_path / "ext_uploads"
    upload_dir.mkdir()

    def make_env(name: str):
        root = tmp_path / name
        q = colab_queue.Queue(root / "queue", clock=lambda: NOW)
        ident = paper.submit([meeting], root, train_dir=train_dir, upload_dir=upload_dir, queue=q, clock=lambda: NOW)
        (root / "verdict.json").write_text(json.dumps({"verdict": "PASS", "races": 2000, "days": 40}), encoding="utf-8")
        return root, q, ident

    # 1. submit cancels pending job without starting Colab.
    root1, q1, id1 = make_env("p1")
    with pytest.raises(ValueError, match="verdict_frozen"):
        paper.submit([meeting], root1, train_dir=train_dir, upload_dir=upload_dir, queue=q1, clock=lambda: NOW)
    assert not q1.items("pending")
    failed1 = q1.items("failed")[0][1]
    assert failed1["id"] == id1 and failed1["status"] == "cancelled" and "verdict_frozen" in failed1["error"]

    # 2. Before run_once (both Queue.run_once and paper.run_day).
    root2, q2, id2 = make_env("p2")
    monkeypatch.setattr(q2, "usage", mock.Mock(side_effect=AssertionError("must not query colab usage")))
    monkeypatch.setattr(colab_queue, "process_start", lambda pid: "test-start")
    assert q2.run_once(1) == 0
    assert not q2.items("pending")
    failed2 = q2.items("failed")[0][1]
    assert failed2["id"] == id2 and failed2["status"] == "cancelled" and "verdict_frozen" in failed2["error"]

    root2b, q2b, id2b = make_env("p2b")
    res2b = paper.run_day("2026-12-23", [meeting], root2b, train_dir=train_dir, upload_dir=upload_dir, queue=q2b, clock=lambda: NOW)
    assert res2b["error"] == "verdict_frozen"
    assert not q2b.items("pending")
    assert q2b.items("failed")[0][1]["id"] == id2b

    # 3. Before collect.
    root3, q3, id3 = make_env("p3")
    assert paper.collect(root3, queue=q3, clock=lambda: NOW) == []
    assert not q3.items("pending")
    failed3 = q3.items("failed")[0][1]
    assert failed3["id"] == id3 and failed3["status"] == "cancelled" and "verdict_frozen" in failed3["error"]


def test_missed_no_wildcard_with_logic_and_separate_meeting_count(tmp_path, monkeypatch):
    _make_frozen_env(tmp_path, monkeypatch)
    # Meeting with 2 Logic files but missing Race_Start_Times.json -> per-race misses, NO wildcard.
    m_logic = _make_au_meeting(tmp_path / "au_root", venue="Randwick")
    logic1 = json.loads((m_logic / "Race_1_Logic.json").read_text(encoding="utf-8"))
    logic1["race_analysis"]["race_number"] = 2
    (m_logic / "Race_2_Logic.json").write_text(json.dumps(logic1), encoding="utf-8")
    (m_logic / "Race_Start_Times.json").unlink()

    with pytest.raises(paper.NoEligibleRaces) as exc_info:
        paper.prepare([m_logic], tmp_path / "out1", clock=lambda: NOW)
    assert [x["race"] for x in exc_info.value.skipped] == ["1", "2"]
    assert all(x["race"] != "*" for x in exc_info.value.skipped)

    # Meeting with NO Logic files -> single meeting-level entry.
    m_empty = tmp_path / "au_root/2026-12-23 Mount Isa Race 1-7"
    m_empty.mkdir(parents=True)
    (m_empty / "Race_Start_Times.json").write_text(
        json.dumps({"source": "sportsbet-allracing", "venue": "Mount Isa", "races": {"1": START_EPOCH}, "abandoned": []}),
        encoding="utf-8",
    )
    with pytest.raises(paper.NoEligibleRaces) as exc_empty:
        paper.prepare([m_empty], tmp_path / "out2", clock=lambda: NOW)
    assert len(exc_empty.value.skipped) == 1
    assert exc_empty.value.skipped[0]["race"] == "*" and exc_empty.value.skipped[0]["level"] == "meeting"

    # Separate counts + alias deduplication for both race-level and meeting-level wildcards.
    root = tmp_path / "paper_root"
    paper._record_missed(root, "2026-12-23", [
        {"race_id": "2026-12-23|2026-12-23 Mount Isa Race 1-7|1", "reason": "a"},
        {"race_id": "2026-12-23|2026-12-23 Mt Isa Race 1-8|1", "reason": "b"},
        {"race_id": "2026-12-23|2026-12-23 Mount Isa Race 1-7|*", "reason": "no_scored_races", "level": "meeting"},
        {"race_id": "2026-12-23|2026-12-23 Mt Isa Race 1-8|*", "reason": "no_scored_races", "level": "meeting"},
    ], clock=lambda: NOW)
    assert paper._missed_counts(root) == (1, 1)
    assert paper._count_missed(root) == 1
    monkeypatch.setattr(paper, "_collect_eligible", lambda *a, **k: ([], paper.Counter()))
    st = paper.settle(root, clock=lambda: NOW)
    assert st["missed_races"] == 1 and st["missed_meetings"] == 1

    # Forward tracker renders meeting-level count separately.
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    monkeypatch.setattr(paper, "settle", lambda root, status_out: {
        "races_collected": 10, "days_collected": 1, "target_races": 2000,
        "target_days": 40, "missed_races": 2, "missed_meetings": 1, "ready": False, "evaluation": None,
    })
    prog = tracker.progress(test, work_dir=tmp_path)
    assert "漏 2 場" in prog["day_note"] and "場次級 1 個" in prog["day_note"]


def test_wa_and_sa_local_date_boundaries(tmp_path):
    # WA (Perth UTC+8): 2026-12-23 22:30 AWST == 2026-12-24 01:30 AEDT (still 2026-12-23 locally!).
    wa_epoch = int(datetime(2026, 12, 23, 22, 30, tzinfo=ZoneInfo("Australia/Perth")).timestamp())
    wa_meeting = _make_au_meeting(tmp_path / "au_wa", day="2026-12-23", venue="Ascot", start_epoch=wa_epoch)
    wa_manifest = paper.prepare([wa_meeting], tmp_path / "out_wa", clock=lambda: NOW)
    assert wa_manifest["date"] == "2026-12-23"
    assert len(wa_manifest["races"]) == 1

    # SA (Adelaide UTC+10:30): 2026-12-23 23:45 ACDT == 2026-12-24 00:15 AEDT (still 2026-12-23 locally!).
    sa_epoch = int(datetime(2026, 12, 23, 23, 45, tzinfo=ZoneInfo("Australia/Adelaide")).timestamp())
    sa_meeting = _make_au_meeting(tmp_path / "au_sa", day="2026-12-23", venue="Morphettville", start_epoch=sa_epoch)
    sa_manifest = paper.prepare([sa_meeting], tmp_path / "out_sa", clock=lambda: NOW)
    assert sa_manifest["date"] == "2026-12-23"
    assert len(sa_manifest["races"]) == 1

    # WA race on 2026-12-24 00:30 AWST inside a 2026-12-23 folder must be rejected.
    wa_next_epoch = int(datetime(2026, 12, 24, 0, 30, tzinfo=ZoneInfo("Australia/Perth")).timestamp())
    wa_bad = _make_au_meeting(tmp_path / "au_wa_bad", day="2026-12-23", venue="Ascot", start_epoch=wa_next_epoch)
    with pytest.raises(paper.NoEligibleRaces):
        paper.prepare([wa_bad], tmp_path / "out_wa_bad", clock=lambda: NOW)


def test_result_coverage_and_unranked():
    seal = {"horses": {str(i): {"horse_name": f"H{i}"} for i in range(1, 7)}}
    rows = [{"horse_no": i, "horse_name": f"H{i}", "placing": p} for i, p in enumerate([1, 2, 2, 4, 5, 6], 1)]
    assert paper._match_seal_result(seal, {"results": rows})[2] == "ok"
    pos, _, status = paper._match_seal_result(seal, {"results": rows[:5]})
    assert status == "ok" and pos["6"] == 999999
    assert paper._match_seal_result(seal, {"results": rows[:4]})[2] == "incomplete_results"
    assert paper._match_seal_result(seal, {"results": rows[:4], "scratched_horse_numbers": [5, 6]})[2] == "ok"


def test_feed_missed_fallback_deduplicates_sealed(tmp_path):
    import au_trial_model_feed as feed
    rid = "2026-12-23|Test|1"
    paper.write_atomic(tmp_path / "missed/2026-12-23.json", {"missed": [{"race_id": rid}, {"race_id": rid}]})
    assert feed._count_missed(tmp_path) == 1
    paper.write_atomic(tmp_path / "seals/2026-12-23/a.json", {"schema": "au-tabicl-seal/v1", "race_id": rid})
    assert feed._count_missed(tmp_path) == 0


def test_trial_feed_keeps_todays_open_races_when_two_later_days_are_sealed(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 25, 9, tzinfo=tz)
    monkeypatch.setattr(trial_feed, "datetime", Clock)
    horse = {"horse_name": "A", "tabicl_p_win": .5, "tabicl_p_top3": .6, "mix_p": .5, "engine_p": .5}
    for day in ("2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27"):
        paper.write_atomic(tmp_path / f"seals/{day}/1.json", {"schema": "au-tabicl-seal/v1", "race_id": day, "date": day,
                                                             "meeting": f"{day} Test Race 1-1", "race_no": 1, "horses": {"1": horse}})
    assert [m["date"] for m in trial_feed.build(tmp_path)["meetings"]] == ["2026-12-27", "2026-12-26", "2026-12-25", "2026-12-24"]


def test_run_day_partial_and_health_alert(tmp_path, monkeypatch):
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    monkeypatch.setattr(paper, "_run_day_locked", lambda *a, **k: {"sealed": 1, "missed": [{"race_id": "x"}], "error": ""})
    assert paper.run_day("2026-12-23", [meeting], tmp_path / "paper")["phase"] == "partial"
    root = tmp_path / "paper"
    paper.write_atomic(root / "runs/2026-12-23.json", {"date": "2026-12-23", "phase": "partial", "finished": NOW.isoformat(), "started": NOW.isoformat(), "stop_verified": True})
    assert paper.check_recent_run(root, clock=lambda: NOW)["warn"]


def test_collect_reads_seals_once(tmp_path, monkeypatch):
    root = tmp_path / "paper"
    races = {}
    for i in range(2000):
        rid = paper.event_id("2026-12-23", "Test", i + 1)
        races[rid] = {}
        paper.write_atomic(root / f"seals/2026-12-23/{i}.json", {"schema": "au-tabicl-seal/v1", "race_id": rid, "date": "2026-12-23", "meeting": "Test", "race_no": i+1})
    paper.write_atomic(root / "submissions/job.json", {"id": "job", "date": "2026-12-23"})
    monkeypatch.setattr(paper, "_load_manifest_for_record", lambda record: (None, {"date": "2026-12-23", "races": races}))
    calls = []
    original = paper._load_seals
    def counted(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(paper, "_load_seals", counted)
    queue = SimpleNamespace(root=root / "queue", items=lambda state: [(None, {"id": "job"})] if state == "pending" else [])
    result = paper.collect(root, queue=queue)
    assert len(result) == 2000 and len(calls) == 1


def test_supervisor_preserves_partial_nonzero(tmp_path):
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    summary = {"date": "2026-12-23", "sealed": 1, "missed": [{"race_id": "x"}], "error": "", "phase": "partial"}
    result = paper.supervise("2026-12-23", [meeting], tmp_path / "paper", runner=lambda *a, **kw: (1, json.dumps(summary)), clock=lambda: NOW)
    assert result["phase"] == "partial" and result["sealed"] == 1


@pytest.mark.parametrize("phase", ["failed", "partial", "done"])
@pytest.mark.parametrize("recovered", [True, False])
def test_supervisor_recovers_immediately_when_stop_unverified(tmp_path, monkeypatch, phase, recovered):
    meeting = tmp_path / "meeting"
    meeting.mkdir()
    calls = []
    stopped = {"ok": False}
    summary = {"date": "2026-12-23", "sealed": 0 if phase == "failed" else 1,
               "missed": [] if phase == "done" else [{"race_id": "x"}],
               "error": "blocked" if phase == "failed" else "", "phase": phase}

    def runner(cmd, **_kw):
        calls.append(cmd[2])
        if cmd[2] == "recover":
            stopped["ok"] = recovered
            return (0 if recovered else 3), "still running"
        return (0 if phase == "done" else 1), json.dumps(summary)

    monkeypatch.setattr(paper, "_verify_queue_stopped", lambda *a, **k: stopped["ok"])
    result = paper.supervise("2026-12-23", [meeting], tmp_path / "paper", runner=runner, clock=lambda: NOW)
    assert calls == ["run-day", "recover"]
    assert result["stop_verified"] is recovered
    assert result["phase"] == (phase if recovered else "failed")
    assert result["sealed"] == summary["sealed"]
    assert ("recover rc=3" in result["error"]) is (not recovered)


def test_trial_feed_keeps_every_meeting_of_latest_two_days(tmp_path):
    for day in ("2026-12-24", "2026-12-25", "2026-12-26"):
        for i in range(10):   # 大日子可以有十個馬場
            meeting = f"{day} Track{i} Race 1-1"
            paper.write_once(tmp_path / f"seals/{day}/{i}.json", {
                "schema": "au-tabicl-seal/v1", "race_id": f"{day}|track{i}|1", "date": day, "meeting": meeting,
                "race_no": 1, "start_utc": f"{day}T02:00:00+00:00", "sealed_at": f"{day}T00:00:00+00:00",
                "horses": {str(n): {"horse_name": f"H{n}", "ability": 70.0, "engine_p": 0.5, "mix_p": 0.5,
                                    "tabicl_p_win": 0.5, "tabicl_p_top3": 0.9} for n in (1, 2)}})
    feed = trial_feed.build(tmp_path)
    assert [sum(m["date"] == d for m in feed["meetings"]) for d in ("2026-12-24", "2026-12-25", "2026-12-26")] == [0, 10, 10]
    assert feed["progress"]["races_sealed"] == 30


def test_tracker_offline_work_dir_isolates_paper_and_status(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    seen = []
    monkeypatch.setattr(paper, "settle", lambda root, status_out: (seen.append((root, status_out)) or {}))
    tracker.progress(test, work_dir=tmp_path)
    assert seen == [(tmp_path / "au_tabicl_paper", tmp_path / test.status_file)]


def test_tracker_offline_check_does_not_overwrite_official_board(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    official = tmp_path / "official"
    official.mkdir()
    board = official / "au.json"
    board.write_text('{"tests": [{"key": "au_tabicl_paper", "count": 129}]}')
    before = board.read_bytes()
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(official))
    monkeypatch.setattr(paper, "settle", lambda root, status_out: {})
    offline = tmp_path / "offline"
    for _ in range(2):
        report = tracker.check(work_dir=offline, push=lambda text: False, tests=(test,))
        assert report[test.key]["count"] == 0
        assert board.read_bytes() == before
    assert json.loads((offline / "forward_tests" / "au.json").read_text())["tests"][0]["count"] == 0


def test_tracker_scheduler_check_publishes_to_configured_board(tmp_path, monkeypatch):
    import codex_delegate
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    board = tracker._forward_board()
    monkeypatch.setattr(tracker, "_forward_board", lambda: board)
    monkeypatch.setattr(tracker, "__file__", str(tmp_path / "scheduler" / "au_forward_tracker.py"))
    monkeypatch.setattr(codex_delegate, "control_root", lambda: tmp_path / "control")
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    monkeypatch.setattr(paper, "settle", lambda root, status_out: {"races_collected": 129})
    tracker.check(work_dir=tmp_path / "scheduler" / "work", push=lambda text: False, tests=(test,))
    assert json.loads((tmp_path / "board" / "au.json").read_text())["tests"][0]["count"] == 129


def test_tracker_scheduler_work_dir_keeps_control_root(tmp_path, monkeypatch):
    import codex_delegate
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "au_tabicl_paper")
    monkeypatch.setattr(codex_delegate, "control_root", lambda: tmp_path)
    seen = []
    monkeypatch.setattr(paper, "settle", lambda root, status_out: (seen.append((root, status_out)) or {}))
    tracker.progress(test, work_dir=Path(tracker.__file__).resolve().parent / "work")
    assert seen == [(tmp_path / "au_tabicl_paper", tmp_path / test.status_file)]


@pytest.mark.parametrize("winner_p,expected", [(0.25, "未分到"), (0.2, "未有歷史重跑"), (0.5, "達標")])
def test_paper_verdict_requires_harm_and_historical_confirmation(winner_p, expected):
    horses = {str(n): dict(engine_p=.25, mix_p=winner_p if n == 1 else (1-winner_p)/3,
                           tabicl_p_top3=.75) for n in range(1, 5)}
    race = dict(horses=horses, race_id="fixture", pos_map={k: int(k) for k in horses}, sp_map={})
    got = paper._compute_verdict([dict(race, date=d) for d in ("2026-12-24", "2026-12-25")])
    assert expected in got["rollback_decision"]["note"]
    assert got["verdict"] == ("PASS" if expected == "達標" else "未證實")
