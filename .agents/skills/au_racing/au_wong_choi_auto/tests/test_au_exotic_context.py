"""Equal day and Sydney model-epoch boundary cases for the warm-fit path."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
import au_exotic_probability as e
import wongchoi_paths

DAY = "2026-12-20"


def test_history_core_passes_sealed_reader(tmp_path):
    core = e.model_probability._core()
    wrapper = e._HistoryCore(core)
    sealed = e.model_probability.SealedSnapshot(tmp_path)
    assert wrapper.load_prediction_rows(tmp_path, 'au', sealed=sealed) == {}


def test_existing_fit_rejects_corrupt_history(prepared, tmp_path, monkeypatch):
    monkeypatch.setattr(e.model_probability, 'collect_meeting', lambda *_: ([], 'corrupt'))
    with pytest.raises(e.model_probability.SnapshotCorrupt):
        e._history_for_existing_fit(tmp_path, DAY, '2026-12-18T12:00:00+11:00')


def test_first_fit_rejects_corrupt_history_without_caching(prepared, tmp_path, monkeypatch):
    monkeypatch.setattr(e.model_probability, "collect_meeting", lambda *_: ([], "corrupt"))
    for _ in range(2):
        with pytest.raises(e.model_probability.SnapshotCorrupt):
            e.historical_races(tmp_path, DAY)
        assert not e._HISTORY


@pytest.fixture
def prepared(monkeypatch, tmp_path):
    core = e.model_probability._core()
    folders = [
        tmp_path / (d + " Example Race 1-8")
        for d in ["2026-08-04", "2026-12-17", "2026-12-18", "2026-12-19", DAY, "2026-12-21"]
    ]
    for folder in folders:
        folder.mkdir()
    monkeypatch.setattr(e.model_probability, "meeting_list", lambda *_: folders)
    monkeypatch.setattr(e.model_probability, "_core", lambda: core)
    monkeypatch.setattr(core, "find_existing_results_file", lambda *_: True)
    calls = []

    def read(_, meeting, reader):
        assert reader is core
        calls.append(meeting.name[:10])
        before = datetime.fromisoformat(meeting.name[:10] + "T10:30:00+11:00")
        return [{"published_at": before.isoformat(), "date": meeting.name[:10]}], "snapshot"

    monkeypatch.setattr(e.model_probability, "collect_meeting", read)
    monkeypatch.setattr(e, "_HISTORY", {})
    monkeypatch.setattr(e, "_DAILY", {})
    monkeypatch.setattr(e, "_FITS", {})
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    return folders, calls, core


def test_warm_equivalence_including_exact_cutoff_equal_epoch(prepared, tmp_path, monkeypatch):
    folders, calls, core = prepared
    cut = core.au_prerace_cutoff(folders[2]).astimezone(timezone.utc).isoformat()
    observed = []
    monkeypatch.setattr(wongchoi_paths, "prediction_snapshot_dir", lambda m, n: observed.append((m.name[:10], n)))
    history = e._history_for_existing_fit(tmp_path, DAY, cut)
    assert calls == ["2026-12-19"]
    assert observed == [(day, name) for day in ("2026-12-17", "2026-12-18") for name in core.SNAPSHOT_DIRS]
    full = [e.model_probability.collect_meeting("au", path, core)[0][0] for path in folders[1:4]]
    prior = lambda rows: e.model_probability.current_model_races(rows, "au", "mid", cut)
    assert prior(history) == prior(full) and len(prior(full)) == 1


def test_epoch_inside_same_day_uses_original_collector(prepared, tmp_path):
    _, calls, _ = prepared
    cut = "2026-12-18T10:59:00+11:00"
    history = e._history_for_existing_fit(tmp_path, DAY, cut)
    assert calls == ["2026-12-18", "2026-12-19"]
    assert [x["date"] for x in e.model_probability.current_model_races(history, "au", "mid", cut)] == ["2026-12-19"]


@pytest.mark.parametrize("old", [False, True])
def test_archive_offline_is_not_turned_into_empty_history(old, prepared, tmp_path, monkeypatch):
    if old:

        def offline(*args):
            raise wongchoi_paths.SnapshotArchiveOffline("test")

        monkeypatch.setattr(wongchoi_paths, "prediction_snapshot_dir", offline)
    else:
        monkeypatch.setattr(e.model_probability, "collect_meeting", lambda *_: ([], "offline"))
    with pytest.raises(wongchoi_paths.SnapshotArchiveOffline):
        e._history_for_existing_fit(tmp_path, DAY, "2026-12-18T12:00:00+11:00")


@pytest.mark.parametrize("state", ["absent", "stale", "today", "broken", "other_root", "good", "no_epoch", "missing_lambda", "invalid_lambda"])
def test_prune_only_for_matching_fit_and_known_epoch(state, prepared, tmp_path, monkeypatch):
    _, calls, _ = prepared
    key = e._cache_key(DAY, tmp_path)
    epoch = "2026-12-18T12:00:00+11:00"
    monkeypatch.setattr(e.model_probability, "au_model_epoch", lambda: None if state == "no_epoch" else epoch)
    path = e._fit_path(DAY)
    if state != "absent":
        path.parent.mkdir()
        item = {
            "status": "not_converged" if state == "stale" else "ok",
            "fit_until": DAY if state == "today" else "2026-12-19",
            "lambda2": 0.75, "lambda3": 0.6, "lambda4": 0.5,
            "key": list(key if state != "other_root" else e._cache_key(DAY, tmp_path / "another")),
        }
        if state == "missing_lambda":
            del item["lambda4"]
        elif state == "invalid_lambda":
            item["lambda3"] = True
        path.write_text("[]" if state == "broken" else json.dumps(item))
    full = []

    def load_all(*args):
        full.append(True)
        e._HISTORY[key] = ([], [], {})

    monkeypatch.setattr(e, "historical_races", load_all)
    monkeypatch.setattr(e.model_probability, "params_before", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(e.stage2, "_read_rows", lambda *_: [])
    ctx = e._daily_context(DAY, tmp_path, tmp_path)
    assert (len(full), len(calls)) == ((0, 1) if state == "good" else (1, 0))
    assert len(ctx["prior"]) == int(state == "good")
    assert not e._FITS


def test_offline_marker_still_checked_for_older_missing_results(prepared, tmp_path, monkeypatch):
    _, _, core = prepared
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *_: None)
    def offline(*_):
        raise wongchoi_paths.SnapshotArchiveOffline('test')
    monkeypatch.setattr(wongchoi_paths, 'prediction_snapshot_dir', offline)
    with pytest.raises(wongchoi_paths.SnapshotArchiveOffline):
        e._history_for_existing_fit(tmp_path, DAY, '2026-12-18T01:00:00Z')


def test_model_epoch_requires_timezone(prepared, tmp_path):
    with pytest.raises(ValueError, match='timezone'):
        e._history_for_existing_fit(tmp_path, DAY, '2026-12-18T12:00:00')
