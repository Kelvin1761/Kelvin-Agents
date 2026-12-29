"""I456（2026-12-29）：香港研究工具唔准再用完整季度統計重評舊賽日。

1. review_auto_weighting：騎練候選讀逐日注入嘅先驗；冇逐日版本嘅候選排除並寫原因；
2. build_hkjc_ranking_dataset：固定季度 prior_* 欄已剷走；
3. train_hkjc_7d_ml_weights／incident_reliability_ab：入口硬停；
4. hkjc_eval_harness.run()：完咗（成功或者失敗）還原環境變數、orchestrator 替身同全域騎練來源。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
REPO = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(SCRIPTS))

import pit_backtest as pit  # noqa: E402
from hkjc_racing_engine import engine_core, live_priors  # noqa: E402

DAY = "2026-04-12"


class _Sentinel(Exception):
    pass


@pytest.fixture(autouse=True)
def _restore_priors():
    saved = (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS)
    yield
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = saved


@pytest.fixture
def rows():
    return pd.DataFrame([
        dict(Date="2026-04-10", SeasonTag="25_26", Jockey="A", Trainer="T", Horse="H", Distance=1200, Win=1, Place=1),
        dict(Date="2026-04-12", SeasonTag="25_26", Jockey="B", Trainer="T", Horse="H", Distance=1200, Win=1, Place=1),
    ])


def _pit_source(as_of=DAY, mode="point_in_time"):
    strong = {"starts": 100.0, "wins": 20.0, "places": 40.0, "win_rate": 20.0, "place_rate": 40.0}
    return types.SimpleNamespace(
        temporal_mode=mode, as_of_date=as_of,
        combo={("A", "T"): strong}, jockey_distance={}, trainer_distance={}, jockey_change={},
    )


# ---------------------------------------------------------------- 1. review_auto_weighting

def test_trainer_signal_candidate_reads_injected_pit_priors():
    import review_auto_weighting as review
    engine_core._TRAINER_SIGNAL_PRIORS = _pit_source()
    out = review.TrainerSignalPriors().apply(
        {"jockey": "A", "trainer": "T"}, {"jockey_score": 60.0, "trainer_score": 60.0},
        {"race_date": DAY, "distance": "1200m"})
    # combo +4 拆 0.55／0.45 —— 數值只可能嚟自注入嗰份
    assert out["jockey_score"] == pytest.approx(62.2)
    assert out["trainer_score"] == pytest.approx(61.8)


@pytest.mark.parametrize("source, ctx", [
    (_pit_source(mode="latest_season_snapshot", as_of=None), {"race_date": DAY}),   # 現有統計
    (_pit_source(as_of="2026-04-11"), {"race_date": DAY}),                          # 錯日
    (_pit_source(), {}),                                                            # 冇日期
])
def test_trainer_signal_candidate_refuses_non_pit_source(source, ctx):
    import review_auto_weighting as review
    engine_core._TRAINER_SIGNAL_PRIORS = source
    with pytest.raises(pit.PointInTimePriorsMissing, match="逐日騎練先驗"):
        review.TrainerSignalPriors().apply({"jockey": "A", "trainer": "T"}, {}, ctx)


def test_trainer_signal_candidate_matches_real_injection(rows):
    """經 pit.inject_as_of 注入嘅 _Priors 欄位名同 key 格式，候選讀得到。"""
    import review_auto_weighting as review
    pit.inject_as_of(rows, DAY)
    source = review.TrainerSignalPriors._source({"race_date": DAY})
    assert source is engine_core._TRAINER_SIGNAL_PRIORS
    assert ("A", "T") in source.combo and ("A", "1200") in source.jockey_distance
    assert ("B", "T") not in source.combo          # 當日賽果唔入
    assert source.combo[("A", "T")]["starts"] == 1.0


def test_full_season_candidates_excluded_with_reasons(rows, monkeypatch):
    import review_auto_weighting as review
    monkeypatch.setattr(review, "build_results_index", lambda roots: {})
    monkeypatch.setattr(review, "hk_meeting_dirs", lambda roots: [])
    result = review.run_review([], [], [], pit_rows=rows)
    excluded = set(result["excluded_candidates"])
    assert excluded == {
        "candidate_debut_overlay", "candidate_class_distance_weight_joint",
        "candidate_draw_history_context", "candidate_draw_history_debut_only",
        "candidate_draw_history_low_confidence", "candidate_draw_history_selective",
    }
    assert all("完整季度" in reason for reason in result["excluded_candidates"].values())
    assert not excluded & set(result["model_summary"]) and not excluded & set(result["debut_race_summary"])
    assert {"current_live", "candidate_trainer_signal_context"} <= set(result["model_summary"])
    text = review.render_markdown(result)
    assert "Excluded Candidates" in text and "candidate_debut_overlay" in text
    for name in ("DebutPriors", "ClassDistanceWeightPriors", "DrawHistoryPriors", "GENERAL_PRIOR_FILES", "STATS_ROOT"):
        assert not hasattr(review, name), name


# ---------------------------------------------------------------- 2. ranking dataset

def test_ranking_dataset_has_no_fixed_season_priors():
    import build_hkjc_ranking_dataset as ds
    for name in ("HistoricalPriors", "PRIORS_ROOT", "_rest_bucket", "_draw_bucket", "_run_style_bucket"):
        assert not hasattr(ds, name), name


# ---------------------------------------------------------------- 3. retired tools

def test_train_7d_ml_weights_is_retired(monkeypatch):
    import train_hkjc_7d_ml_weights as train
    monkeypatch.setattr(train, "build_dataset", lambda *a, **k: pytest.fail("must not rescore"))
    args = argparse.Namespace(meeting_root=[], results_root=[])
    with pytest.raises(SystemExit) as exc:
        train.run_training(args)
    assert exc.value.code == train.RETIRED
    assert "hkjc_eval_harness" in train.RETIRED and "逐日" in train.RETIRED
    monkeypatch.setattr(sys, "argv", ["train_hkjc_7d_ml_weights.py"])
    with pytest.raises(SystemExit) as exc:
        train.main()
    assert exc.value.code == train.RETIRED


def test_incident_reliability_ab_is_retired(monkeypatch, tmp_path):
    path = REPO / "docs/audits/hkjc-season-opening-20260910/incident_reliability_ab.py"
    spec = importlib.util.spec_from_file_location("incident_reliability_ab_i456", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_load_archive", lambda *a: pytest.fail("must not rescore"))
    monkeypatch.setattr(module, "_load_opening", lambda *a: pytest.fail("must not read snapshots"))
    monkeypatch.setattr(sys, "argv", ["incident_reliability_ab.py", "--out", str(tmp_path / "x.json")])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == module.RETIRED and "hkjc_eval_harness" in module.RETIRED
    assert not (tmp_path / "x.json").exists()


# ---------------------------------------------------------------- 4. harness restores process state

def _process_state(orch):
    return (
        {name: os.environ.get(name) for name in ("WC_HKJC_LIVE_CARD", "WC_DISABLE_HKJC_PROFILE_ENRICH",
                                                 "WC_DISABLE_POST_SUCCESS_DEPLOY")},
        orch._atomic_write_json, orch.write_prepared_race_outputs,
        vars(orch.HKJCAutoOrchestrator)["_emit_event"],
        live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS,
    )


def _harness(monkeypatch, tmp_path, rows):
    import hkjc_eval_harness as harness
    import hkjc_auto_orchestrator as orch
    # 安全網：就算還原壞咗都唔污染之後嘅測試；斷言喺 teardown 之前做，所以照樣量到。
    for name in ("_atomic_write_json", "write_prepared_race_outputs"):
        monkeypatch.setattr(orch, name, getattr(orch, name))
    monkeypatch.setattr(orch.HKJCAutoOrchestrator, "_emit_event", vars(orch.HKJCAutoOrchestrator)["_emit_event"])
    monkeypatch.setenv("WC_HKJC_LIVE_CARD", "1")              # 例如由 live job 叫
    monkeypatch.delenv("WC_DISABLE_HKJC_PROFILE_ENRICH", raising=False)
    monkeypatch.setenv("WC_DISABLE_POST_SUCCESS_DEPLOY", "0")
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    snapshot = types.SimpleNamespace(temporal_mode="latest_season_snapshot", as_of_date=None)
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = snapshot, snapshot
    return harness, orch


def test_harness_restores_state_after_success(rows, tmp_path, monkeypatch):
    harness, orch = _harness(monkeypatch, tmp_path, rows)
    monkeypatch.setattr(harness, "discover_meetings", lambda *a, **k: [])
    before = _process_state(orch)
    assert harness.main(["run", "--out", str(tmp_path / "x.jsonl")]) == 0
    assert _process_state(orch) == before
    assert "WC_DISABLE_HKJC_PROFILE_ENRICH" not in os.environ


def test_harness_restores_state_after_failure(rows, tmp_path, monkeypatch):
    harness, orch = _harness(monkeypatch, tmp_path, rows)
    monkeypatch.setattr(harness, "discover_meetings", lambda *a, **k: [tmp_path / f"{DAY}_ShaTin"])
    before = _process_state(orch)
    real_inject = pit.inject_as_of
    seen = []

    def inject_then_fail(all_rows, day):
        real_inject(all_rows, day)
        # 失敗嗰刻：替身、replay 環境、PIT 來源全部生效緊
        seen.append((os.environ["WC_HKJC_LIVE_CARD"], orch._atomic_write_json is before[1],
                     engine_core._TRAINER_SIGNAL_PRIORS.temporal_mode))
        raise _Sentinel
    monkeypatch.setattr(pit, "inject_as_of", inject_then_fail)
    with pytest.raises(_Sentinel):
        harness.main(["run", "--out", str(tmp_path / "x.jsonl")])
    assert seen == [("0", False, "point_in_time")]
    assert _process_state(orch) == before
