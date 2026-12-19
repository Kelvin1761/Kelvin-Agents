"""Synthetic contract for the existing snapshot selector, including quirks."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))
import unified_reflector_core as core
from wongchoi_paths import SnapshotArchiveOffline


def meeting(tmp_path):
    p = tmp_path / '2026-12-19 Test Race 1-8'; p.mkdir(); return p


def snap(meeting_dir, name, created, *, tree='_prediction_snapshots', score=True, scope=None):
    path = meeting_dir / tree / name; path.mkdir(parents=True)
    (path / 'manifest.json').write_text(json.dumps({'created_at': created}))
    if score: (path / 'Race_1_Auto_Scoring.csv').write_text('synthetic\n')
    if scope is not None: (path / 'Race_Snapshot_Scope.json').write_text(scope)
    return path


def test_au_exact_cutoff_excluded_and_older_days_accepted(tmp_path):
    m = meeting(tmp_path)
    prior = snap(m, 'prior', '2026-12-18T23:59:00+11:00')
    snap(m, 'exact', '2026-12-19T11:30:00+11:00')
    snap(m, 'after', '2026-12-19T11:31:00+11:00')
    path, created, cutoff = core.select_prerace_snapshot(m, 'au')
    assert path == prior and created.date().isoformat() == '2026-12-18'
    assert (cutoff.hour, cutoff.minute) == (11, 30)


def test_latest_valid_skips_missing_scores_bad_json_naive_and_per_race(tmp_path):
    m = meeting(tmp_path)
    good = snap(m, 'good', '2026-12-19T10:00:00+11:00')
    snap(m, 'later_noscores', '2026-12-19T11:25:00+11:00', score=False)
    snap(m, 'later_perrace', '2026-12-19T11:24:00+11:00', scope='{"scope":"per_race"}')
    snap(m, 'later_invalid_scope', '2026-12-19T11:23:00+11:00', scope='{')
    snap(m, 'naive', '2026-12-19T11:29:00')
    bad = snap(m, 'bad_manifest', '2026-12-19T11:29:00+11:00')
    (bad / 'manifest.json').write_text('{')
    assert core.select_prerace_snapshot(m, 'au')[0] == good


def test_equal_timestamp_prefers_names_order(tmp_path):
    m = meeting(tmp_path)
    a = snap(m, 'a', '2026-12-19T10:00:00+11:00', tree='Prediction_Snapshots')
    b = snap(m, 'b', '2026-12-19T10:00:00+11:00', tree='_prediction_snapshots')
    assert core.select_prerace_snapshot(m, 'au')[0] == a
    assert core.select_prerace_snapshot(m, 'au', names=('_prediction_snapshots', 'Prediction_Snapshots'))[0] == b


def test_equal_timestamp_prefers_first_manifest_iteration(tmp_path, monkeypatch):
    m = meeting(tmp_path)
    a = snap(m, 'a', '2026-12-19T10:00:00+11:00')
    b = snap(m, 'b', '2026-12-19T10:00:00+11:00')
    class Tree:
        def glob(self, pattern): return iter([b / 'manifest.json', a / 'manifest.json'])
    monkeypatch.setattr(core, 'prediction_snapshot_dir', lambda *_: Tree())
    assert core.select_prerace_snapshot(m, 'au', names=('synthetic',))[0] == b


def test_unknown_scope_and_one_csv_currently_accepted(tmp_path):
    m = meeting(tmp_path)
    a = snap(m, 'incomplete', '2026-12-19T10:00:00+11:00', scope='{"scope":"unknown"}')
    # Current existence gate is not a completeness, digest, or seal-time check.
    assert core.select_prerace_snapshot(m, 'au')[0] == a


@pytest.mark.parametrize('payload', ['[]', 'null', '"text"'])
def test_non_mapping_scope_is_not_eligible(tmp_path, payload):
    m = meeting(tmp_path)
    snap(m, 'bad_scope', '2026-12-19T10:00:00+11:00', scope=payload)
    assert core.select_prerace_snapshot(m, 'au')[0] is None
    earlier = snap(m, 'earlier', '2026-12-19T09:59:00+11:00')
    assert core.select_prerace_snapshot(m, 'au')[0] == earlier


def test_valid_newer_choice_does_not_read_older_score_lists(tmp_path, monkeypatch):
    m = meeting(tmp_path)
    earlier = snap(m, 'earlier', '2026-12-19T09:59:00+11:00')
    latest = snap(m, 'latest', '2026-12-19T10:01:00+11:00')
    original = Path.glob
    def traced(path, pattern):
        assert path != earlier
        if path == latest:
            yield path / 'Race_1_Auto_Scoring.csv'
            pytest.fail('does not need a second matching score file')
        yield from original(path, pattern)
    monkeypatch.setattr(Path, 'glob', traced)
    assert core.select_prerace_snapshot(m, 'au')[0] == latest


def test_unavailable_archive_propagates_even_with_other_tree_candidate(tmp_path, monkeypatch):
    m = meeting(tmp_path)
    snap(m, 'local', '2026-12-19T10:00:00+11:00', tree='Prediction_Snapshots')
    original = core.prediction_snapshot_dir
    def resolve(meet, name):
        if name == '_prediction_snapshots': raise SnapshotArchiveOffline('synthetic')
        return original(meet, name)
    monkeypatch.setattr(core, 'prediction_snapshot_dir', resolve)
    with pytest.raises(SnapshotArchiveOffline): core.select_prerace_snapshot(m, 'au')


def test_hk_requires_first_race_time_and_uses_earliest_time(tmp_path):
    m = meeting(tmp_path)
    card1 = m / 'Race 1 排位表.md'; card2 = m / 'Race 2 排位表.md'
    card2.write_text('時間: 18:00\n')
    snap(m, 'pre', '2026-12-19T17:30:00+08:00')
    assert core.select_prerace_snapshot(m, 'hkjc') == (None, None, None)
    card1.write_text('時間: 18:35\n')
    path, _, off = core.select_prerace_snapshot(m, 'hkjc')
    assert path.name == 'pre' and off.hour == 18 and off.minute == 0


def test_required_glob_and_no_cutoff(tmp_path):
    m = meeting(tmp_path)
    snap(m, 'one', '2026-12-19T10:00:00+11:00')
    path, created, cutoff = core.select_prerace_snapshot(m, 'au', required_glob='Race_2_Auto_Scoring.csv')
    assert path is None and created is None and cutoff is not None
    invalid = tmp_path / 'no-date'; invalid.mkdir()
    assert core.select_prerace_snapshot(invalid, 'au') == (None, None, None)
