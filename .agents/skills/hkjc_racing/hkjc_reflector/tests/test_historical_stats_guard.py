"""2026-12-28：重評香港舊賽日嘅正式工具一定要用逐日騎練統計，冇就大聲停。

live_priors 對舊賽日只收 point_in_time 來源（同日重評亦會因 stats_meta.json 已含當日賽果而拒收現有統計），
拒收時騎練分靜靜退中性。呢度鎖住入口唔會再靜靜咁行落去；live_priors 防護本身唔郁。
見 docs/plans/2026-12-28-hkjc-historical-stats-audit.md。
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pandas as pd
import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pit_backtest as pit  # noqa: E402
import rescore_backtest as bt  # noqa: E402
# 喺任何 monkeypatch 之前 import：模組會將 import 嗰陣嘅 pit.load_all_rows 存入
# _ORIGINAL_LOAD_ALL_ROWS，遲 import 就會存低測試假函數，污染同一 process 後續測試。
import hkjc_history_replay_pit as history  # noqa: E402
from hkjc_racing_engine import engine_core, live_priors  # noqa: E402

DAY = "2026-04-12"


class _Sentinel(Exception):
    pass


@pytest.fixture
def rows():
    return pd.DataFrame([
        dict(Date="2026-04-10", SeasonTag="25_26", Jockey="A", Trainer="T", Horse="H", Distance=1200, Win=1, Place=1),
        dict(Date="2026-04-12", SeasonTag="25_26", Jockey="B", Trainer="T", Horse="H", Distance=1200, Win=1, Place=1),
    ])


@pytest.fixture(autouse=True)
def _restore_priors():
    saved = (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS)
    yield
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = saved


def _snapshot():
    return types.SimpleNamespace(temporal_mode="latest_season_snapshot", as_of_date=None)


def _state():
    return (getattr(live_priors._JT_RATINGS, "temporal_mode", None), getattr(live_priors._JT_RATINGS, "as_of_date", None),
            getattr(engine_core._TRAINER_SIGNAL_PRIORS, "as_of_date", None))


def test_current_snapshot_is_refused(rows):
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = _snapshot(), _snapshot()
    with pytest.raises(pit.PointInTimePriorsMissing, match="逐日統計"):
        pit.require_point_in_time_priors(DAY)
    live_priors._JT_RATINGS = engine_core._TRAINER_SIGNAL_PRIORS = None
    with pytest.raises(pit.PointInTimePriorsMissing):
        pit.require_point_in_time_priors(DAY)


def test_matching_injection_passes_and_wrong_day_fails(rows):
    pit.inject_as_of(rows, DAY)
    pit.require_point_in_time_priors(DAY)
    with pytest.raises(pit.PointInTimePriorsMissing):
        pit.require_point_in_time_priors("2026-04-13")
    engine_core._TRAINER_SIGNAL_PRIORS = _snapshot()          # 一邊漏咗都要停
    with pytest.raises(pit.PointInTimePriorsMissing, match="TRAINER_SIGNAL_PRIORS"):
        pit.require_point_in_time_priors(DAY)


def test_preserved_priors_restores_even_on_error(rows):
    before = (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS)
    with pytest.raises(_Sentinel):
        with pit.preserved_priors():
            pit.inject_as_of(rows, DAY)
            raise _Sentinel
    assert (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS) == before


def test_guard_itself_unchanged():
    """live_priors 防護冇放寬：舊賽日現有統計照舊唔安全。"""
    assert not live_priors.temporal_source_is_safe(_snapshot(), DAY)


# ---------------------------------------------------------------- rescore_backtest CLI

def test_rescore_cli_injects_pit_per_meeting(rows, monkeypatch):
    seen = []
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(bt, "rescore_meeting", lambda md, **k: (seen.append((md.name, _state())), ([], []))[1])
    monkeypatch.setattr(sys, "argv", ["rescore_backtest.py", f"{DAY}_ShaTin", "2026-04-13_HappyValley", "--json"])
    assert bt.main() == 0
    assert seen == [(f"{DAY}_ShaTin", ("point_in_time", DAY, DAY)),
                    ("2026-04-13_HappyValley", ("point_in_time", "2026-04-13", "2026-04-13"))]


def test_rescore_cli_stops_when_pit_rows_unavailable(monkeypatch):
    def boom():
        raise OSError("stats missing")
    monkeypatch.setattr(pit, "load_all_rows", boom)
    monkeypatch.setattr(bt, "rescore_meeting", lambda *a, **k: pytest.fail("must not score"))
    monkeypatch.setattr(sys, "argv", ["rescore_backtest.py", f"{DAY}_ShaTin"])
    with pytest.raises(SystemExit, match="拒絕用現有統計"):
        bt.main()


def test_rescore_cli_rejects_undated_folder(rows, monkeypatch):
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(bt, "rescore_meeting", lambda *a, **k: pytest.fail("must not score"))
    monkeypatch.setattr(sys, "argv", ["rescore_backtest.py", "ShaTin_latest"])
    with pytest.raises(SystemExit, match="YYYY-MM-DD"):
        bt.main()


# ---------------------------------------------------------------- eval harness

def test_harness_no_pit_is_refused(tmp_path):
    import hkjc_eval_harness as harness
    with pytest.raises(SystemExit) as exc:
        harness.main(["run", "--no-pit", "--out", str(tmp_path / "x.jsonl")])
    assert exc.value.code == harness.NO_PIT_REFUSED


def _harness_env(tmp_path, monkeypatch):
    import hkjc_eval_harness as harness
    import hkjc_auto_orchestrator as orch
    # run() 會改呢啲全域設定；先登記，測試完由 monkeypatch 還原
    for name in ("_atomic_write_json", "write_prepared_race_outputs"):
        monkeypatch.setattr(orch, name, getattr(orch, name))
    monkeypatch.setattr(orch.HKJCAutoOrchestrator, "_emit_event", orch.HKJCAutoOrchestrator._emit_event)
    for name in ("WC_HKJC_LIVE_CARD", "WC_DISABLE_HKJC_PROFILE_ENRICH", "WC_DISABLE_POST_SUCCESS_DEPLOY"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(harness, "discover_meetings", lambda *a, **k: [tmp_path / f"{DAY}_ShaTin"])
    return harness


def test_harness_stops_if_injection_leaves_current_snapshot(rows, tmp_path, monkeypatch):
    harness = _harness_env(tmp_path, monkeypatch)
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(pit, "inject_as_of", lambda *a, **k: 0)     # 例如 arm 包錯咗
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = _snapshot(), _snapshot()
    with pytest.raises(pit.PointInTimePriorsMissing, match=f"賽日 {DAY}_ShaTin 停低"):
        harness.main(["run", "--out", str(tmp_path / "x.jsonl")])


def _record_harness_rows(tmp_path, monkeypatch):
    """跑 harness 到第一次注入就停，交返 harness 實際用嘅 PIT rows。"""
    harness = _harness_env(tmp_path, monkeypatch)
    seen = []

    def record(all_rows, day):
        seen.append(all_rows)
        raise _Sentinel
    monkeypatch.setattr(pit, "inject_as_of", record)
    with pytest.raises(_Sentinel):
        harness.main(["run", "--out", str(tmp_path / "x.jsonl")])
    return seen[0]


def test_harness_plain_path_keeps_baseline_seasons(rows, tmp_path, monkeypatch):
    """一般 harness（forward 重核同用）唔可以靜靜加舊季。"""
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(history, "old_season_rows", lambda before: pytest.fail("plain path must not read old seasons"))
    assert _record_harness_rows(tmp_path, monkeypatch) is rows


def test_harness_extended_path_adds_old_seasons(rows, tmp_path, monkeypatch):
    """歷史回放（hkjc_history_replay_eval 換 loader）先至食舊季。"""
    old = rows.iloc[:1].copy()
    old["Date"], old["SeasonTag"] = "2021-01-01", "20_21"
    monkeypatch.setattr(history, "_ORIGINAL_LOAD_ALL_ROWS", lambda: rows)
    monkeypatch.setattr(history, "old_season_rows", lambda before: old)
    monkeypatch.setattr(pit, "load_all_rows", history.load_all_rows_extended)
    used = _record_harness_rows(tmp_path, monkeypatch)
    assert sorted(used["Date"]) == ["2021-01-01", "2026-04-10", "2026-04-12"]


def test_plain_entries_score_same_as_baseline(rows, monkeypatch):
    """已有足夠統計時，一般入口注入嘅騎練分／先驗同基準（只用 load_all_rows）一模一樣。"""
    pit.inject_as_of(rows, DAY)
    expected = (live_priors._JT_RATINGS.jockey, live_priors._JT_RATINGS.trainer,
                engine_core._TRAINER_SIGNAL_PRIORS.combo, engine_core._TRAINER_SIGNAL_PRIORS.jockey_distance,
                engine_core._TRAINER_SIGNAL_PRIORS.trainer_distance, engine_core._TRAINER_SIGNAL_PRIORS.jockey_change)
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = _snapshot(), _snapshot()
    seen = []

    def capture(md, **_k):
        r, p = live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS
        seen.append((r.jockey, r.trainer, p.combo, p.jockey_distance, p.trainer_distance, p.jockey_change))
        return [], []
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(history, "old_season_rows", lambda before: pytest.fail("plain path must not read old seasons"))
    monkeypatch.setattr(bt, "rescore_meeting", capture)
    for argv in (["rescore_backtest.py", f"{DAY}_ShaTin"], ["pit_backtest.py", f"{DAY}_ShaTin"]):
        monkeypatch.setattr(sys, "argv", argv)
        (bt.main if argv[0].startswith("rescore") else pit.main)()
    assert seen == [expected, expected]


# ---------------------------------------------------------------- review_auto_weighting / ranking dataset

def _stub_review(monkeypatch, review, seen):
    for name in ("DebutPriors", "TrainerSignalPriors", "ClassDistanceWeightPriors", "DrawHistoryPriors"):
        monkeypatch.setattr(review, name, lambda *a, **k: types.SimpleNamespace(apply=None))
    monkeypatch.setattr(review, "build_results_index", lambda roots: {DAY: Path("results.json")})
    monkeypatch.setattr(review, "hk_meeting_dirs", lambda roots: [Path(f"{DAY}_ShaTin")])

    def record(*_a, **_k):
        seen.append(_state())
        raise _Sentinel
    return record


def test_review_injects_pit_and_restores(rows, monkeypatch):
    import review_auto_weighting as review
    seen = []
    monkeypatch.setattr(review, "load_published_mainline_predictions", _stub_review(monkeypatch, review, seen))
    live_priors._JT_RATINGS = before = _snapshot()
    with pytest.raises(_Sentinel):
        review.run_review([], [], [], pit_rows=rows)
    assert seen == [("point_in_time", DAY, DAY)]
    assert live_priors._JT_RATINGS is before


def test_review_stops_when_pit_rows_unavailable(monkeypatch):
    import review_auto_weighting as review
    def boom():
        raise RuntimeError("PIT source preflight failed")
    monkeypatch.setattr(pit, "load_all_rows", boom)
    with pytest.raises(pit.PointInTimePriorsMissing, match="拒絕用現有統計"):
        review.run_review([], [], [])


def test_ranking_dataset_injects_pit_and_restores(rows, monkeypatch):
    import build_hkjc_ranking_dataset as ds
    seen = []
    monkeypatch.setattr(ds, "HistoricalPriors", lambda *a, **k: None)
    monkeypatch.setattr(ds, "build_results_index", lambda roots: {DAY: Path("results.json")})
    monkeypatch.setattr(ds, "hk_meeting_dirs", lambda roots: [Path(f"{DAY}_ShaTin")])
    monkeypatch.setattr(ds, "_dedup_meeting_dirs", lambda dirs: dirs)

    def record(*_a, **_k):
        seen.append(_state())
        raise _Sentinel
    monkeypatch.setattr(ds, "load_results", record)
    live_priors._JT_RATINGS = before = _snapshot()
    with pytest.raises(_Sentinel):
        ds.build_rows([], [], pit_rows=rows)
    assert seen == [("point_in_time", DAY, DAY)]
    assert live_priors._JT_RATINGS is before


def test_empty_prior_history_is_refused(rows):
    with pytest.raises(pit.PointInTimePriorsMissing):
        pit.inject_as_of(rows, "2026-04-10")
        pit.require_point_in_time_priors("2026-04-10")


def test_cli_restores_both_sources(rows, monkeypatch):
    before = (_snapshot(), _snapshot())
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = before
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(bt, "rescore_meeting", lambda *a, **k: ([], []))
    monkeypatch.setattr(sys, "argv", ["rescore_backtest.py", f"{DAY}_ShaTin"])
    bt.main()
    assert (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS) == before


def test_empty_ratings_are_refused_and_previous_sources_preserved(rows):
    before = (_snapshot(), _snapshot())
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = before
    rows["Trainer"] = None
    with pytest.raises(pit.PointInTimePriorsMissing, match="評分為空"):
        pit.inject_as_of(rows, DAY)
    assert (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS) == before


def test_guard_rejects_empty_ratings_even_with_matching_dates(rows):
    pit.inject_as_of(rows, DAY)
    live_priors._JT_RATINGS.jockey = {}
    with pytest.raises(pit.PointInTimePriorsMissing, match="評分為空"):
        pit.require_point_in_time_priors(DAY)


def test_history_module_keeps_real_original_loader():
    """_ORIGINAL_LOAD_ALL_ROWS 一定係 pit_backtest 真正嘅 load_all_rows，唔係測試假函數。"""
    original = history._ORIGINAL_LOAD_ALL_ROWS
    assert original.__module__ == pit.__name__ and original.__name__ == "load_all_rows"
    assert not hasattr(pit, "load_historical_rows")      # 一般路徑唔再有混舊季 loader


def test_extended_loader_feeds_old_season_days(rows, monkeypatch):
    old = rows.iloc[:1].copy()
    old["Date"] = "2021-01-01"
    old["SeasonTag"] = "20_21"
    monkeypatch.setattr(history, "_ORIGINAL_LOAD_ALL_ROWS", lambda: rows)
    monkeypatch.setattr(history, "old_season_rows", lambda before: old)
    result = history.load_all_rows_extended()
    assert pit.inject_as_of(result, "2021-01-06") == 1
    pit.require_point_in_time_priors("2021-01-06")


def test_plain_rows_refuse_old_season_day_loudly(rows):
    """一般路徑重評統計季度之前嘅舊賽日：大聲拒絕，並講明係邊日。"""
    with pytest.raises(pit.PointInTimePriorsMissing, match="2021-01-06"):
        pit.inject_as_of(rows, "2021-01-06")


def test_prun_treats_first_season_as_warmup():
    import hkjc_history_replay_prun as prun
    assert prun.WARMUP_SEASON == 2019
    assert prun.SEASONS[0] == ("2020-08-01", "2021-07-31")
    assert all(not since.startswith("2019") for since, _ in prun.SEASONS)
    assert prun.SEASONS[-1] == ("2026-08-01", "2027-07-31")


def test_season_tag_single_definition():
    import pit_sources
    assert pit._season_tag is pit_sources.season_tag
    assert pit._season_tag("2026-12-23") == "26_27" and pit._season_tag("2020-07-31") == "19_20"


def test_pit_cli_restores_on_success_and_failure(rows, monkeypatch):
    before = (_snapshot(), _snapshot())
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = before
    monkeypatch.setattr(pit, "load_all_rows", lambda: rows)
    monkeypatch.setattr(sys, "argv", ["pit_backtest.py", f"{DAY}_ShaTin"])
    monkeypatch.setattr(bt, "rescore_meeting", lambda *a, **k: ([], []))
    assert pit.main() == 0
    assert (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS) == before
    def fail(*args, **kwargs):
        raise _Sentinel
    monkeypatch.setattr(bt, "rescore_meeting", fail)
    with pytest.raises(_Sentinel):
        pit.main()
    assert (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS) == before


def test_ranking_dataset_stops_when_pit_rows_unavailable(monkeypatch):
    import build_hkjc_ranking_dataset as ds
    def fail():
        raise OSError("missing")
    monkeypatch.setattr(pit, "load_all_rows", fail)
    with pytest.raises(pit.PointInTimePriorsMissing, match="拒絕用現有統計"):
        ds.build_rows([], [])
