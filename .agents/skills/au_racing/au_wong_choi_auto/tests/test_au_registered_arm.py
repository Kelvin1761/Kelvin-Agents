import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from au_registered_arm import compile_au_arm, mappable_templates, fit_weights
from au_hypothesis_forward import ARMS


def manifest():
    return {'arm_id': 'au-new', 'dsl': {'domain': 'au', 'template_id': 'days_ind',
            'cohort': ['days:隔 36–89 日'], 'direction': 'model_over', 'params': {}}}


def test_existing_mechanism_is_a_new_arm():
    result = compile_au_arm(manifest())
    assert result.term == ARMS['EXP-20261201-07'].terms[0]
    assert result.same_mechanism_as == 'EXP-20261201-07'
    assert result.arm_id != result.same_mechanism_as
    assert mappable_templates() == ('days_ind', 'venue_poor', 'third_up', 'trip_cut')


@pytest.mark.parametrize(('changes', 'reason'), [
    ({'domain': 'hkjc'}, 'cross-domain'),
    ({'template_id': 'unknown'}, 'unsupported AU template'),
    ({'cohort': ['days:隔 36–89 日', 'other']}, 'exactly one cohort'),
    ({'direction': 'model_under'}, 'direction'),
])
def test_reject_unsupported(changes, reason):
    obj = copy.deepcopy(manifest())
    obj['dsl'].update(changes)
    with pytest.raises(ValueError, match=reason):
        compile_au_arm(obj)


def test_reject_reuse_old_id():
    obj = manifest()
    obj['arm_id'] = 'EXP-20261201-07'
    with pytest.raises(ValueError, match='new arm ID'):
        compile_au_arm(obj)


# ---------------------------------------------------------------- fit_weights (SL-PR3c-1)
import hashlib as _hashlib
import json as _json

import numpy as _np
import pytest as _pytest

import au_registered_arm as _ra


def test_safe_path_rejects_parent_traversal_before_collapsing_link(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (root / 'link').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match='parent traversal'):
        _ra._safe_path(root / 'link' / '..' / 'file', root)
    with pytest.raises(ValueError, match='parent traversal'):
        _ra._safe_path(root, root / 'link' / '..')


@pytest.mark.parametrize('case', ['meeting_symlink', 'wrong_offload', 'offload_symlink', 'valid_offload'])
def test_snapshot_collector_checks_identity_before_selection(tmp_path, monkeypatch, case):
    import corpus_paths
    import wongchoi_paths as paths
    from types import SimpleNamespace
    name = '2026-06-01_Test'
    root, archive = tmp_path / 'corpus', tmp_path / 'archive'
    root.mkdir()
    folder = root / name
    if case == 'meeting_symlink':
        target = root / '2026-07-01_Other'
        target.mkdir()
        folder.symlink_to(target, target_is_directory=True)
    else:
        folder.mkdir()
        target_name = '2026-07-01_Other' if case == 'wrong_offload' else name
        target = archive / 'au' / target_name / '_prediction_snapshots'
        if case == 'offload_symlink':
            other = archive / 'au' / '2026-07-01_Other' / '_prediction_snapshots'
            other.mkdir(parents=True)
            target.parent.mkdir(parents=True)
            target.symlink_to(other, target_is_directory=True)
        else:
            target.mkdir(parents=True)
        paths.snapshot_offload_marker(folder).write_text(_json.dumps({'archive_relpath': f'au/{target_name}/_prediction_snapshots'}))
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(paths, 'SNAPSHOT_ARCHIVE_ROOT', archive)
    monkeypatch.setattr(corpus_paths, 'corpus_roots', lambda *_: [root])
    called = []
    core = SimpleNamespace(SNAPSHOT_DIRS=('Prediction_Snapshots', '_prediction_snapshots'),
                           select_prerace_snapshot=lambda *a: called.append(True) or (None, None, None))
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: core)
    if case == 'valid_offload':
        assert _ra.snapshot_races(_ra.as_arm(_compiled()), [name]) == []
        assert called == [True]
    else:
        with pytest.raises(ValueError):
            _ra.snapshot_races(_ra.as_arm(_compiled()), [name])
        assert not called


def _corpus(effect, *, days=40, start="2026-08-10", seed=7):
    """Synthetic BASE-style corpus: horses with days 36–89 place less often than
    ability implies when effect < 0 (model overrates them)."""
    from datetime import date, timedelta
    rng = _np.random.default_rng(seed)
    races = []
    d0 = date.fromisoformat(start)
    for d in range(days):
        day = (d0 + timedelta(days=d)).isoformat()
        for r in range(8):
            n = 10
            ability = rng.normal(0, 1, n)
            gap = rng.choice([10, 20, 50, 60, 120], n)
            cohort = (gap >= 36) & (gap <= 89)
            latent = 1.2 * ability + effect * cohort + rng.gumbel(size=n)
            order = _np.argsort(-latent)
            pos = _np.empty(n, int); pos[order] = _np.arange(1, n + 1)
            rows = [{"n": i + 1, "pos": int(pos[i]), "ability": float(ability[i]), "features": {},
                     "days_since_last": float(gap[i])} for i in range(n)]
            races.append({"date": day, "meeting": f"{day}_M{d}", "race": r + 1, "rows": rows})
    return _json.dumps({"races": races}).encode()


def _collector(raw):
    """Stands in for the prerace-snapshot collector: returns the synthetic races
    (ability, pos, days_since_last per row) for the whitelisted meetings."""
    races = _json.loads(raw)["races"]
    def collect(arm, meetings):
        wanted = set(meetings)
        return [r for r in races if r["meeting"] in wanted]
    return collect


def _compiled():
    from au_registered_arm import compile_au_arm
    return compile_au_arm({"arm_id": "au-new", "dsl": {"domain": "au", "template_id": "days_ind",
                           "cohort": ["days:隔 36–89 日"], "direction": "model_over", "params": {}}})


def test_fit_recovers_negative_weight_and_seals_once(tmp_path):
    raw = _corpus(-0.8)
    doc = _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                          direction="model_over", collect_races=_collector(raw))
    w = doc["weights"]["days36_89"]
    assert w < 0 and doc["fit"]["devdata_sha256"] == _hashlib.sha256(raw).hexdigest()
    sha = _ra.seal_frozen(tmp_path, doc)
    assert _ra.seal_frozen(tmp_path, doc) == sha            # idempotent
    assert _ra.load_frozen(tmp_path, "au-new", sha)["weights"] == doc["weights"]
    refit = dict(doc, weights={"days36_89": w * 2})
    with _pytest.raises(ValueError, match="refit"):
        _ra.seal_frozen(tmp_path, refit)
    path = tmp_path / "learning" / "frozen" / "au-new" / (sha + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with _pytest.raises(ValueError, match="hash"):
        _ra.load_frozen(tmp_path, "au-new", sha)


def test_fit_rejects_wrong_direction_and_late_dates():
    with _pytest.raises(ValueError, match="contradicts"):
        raw = _corpus(+0.8)
        _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                        direction="model_over", collect_races=_collector(raw))
    with _pytest.raises(ValueError, match="on/after"):
        _ra.fit_weights(_compiled(), _corpus(-0.8), fit_cutoff="2026-09-01", born="2026-12-01T00:00:00+00:00",
                        direction="model_over", collect_races=_collector(raw))
    # born (Sydney date) also caps the window even when fit_cutoff is later.
    with _pytest.raises(ValueError, match="on/after"):
        _ra.fit_weights(_compiled(), _corpus(-0.8), fit_cutoff="2026-12-31", born="2026-09-01T00:00:00+00:00",
                        direction="model_over", collect_races=_collector(raw))


def test_fit_rejects_empty_cohort():
    raw = _json.loads(_corpus(-0.8))
    for race in raw["races"]:
        for x in race["rows"]:
            x["days_since_last"] = 10.0
    with _pytest.raises(ValueError):
        _ra.fit_weights(_compiled(), _json.dumps(raw).encode(), fit_cutoff="2026-11-30",
                        born="2026-12-01T00:00:00+00:00", direction="model_over",
                        collect_races=_collector(_json.dumps(raw).encode()))



def test_fit_uses_only_whitelisted_prerace_races():
    raw = _corpus(-0.8, days=30)
    dev = _json.loads(raw)
    # The collector also returns a late meeting and an extra race not in the dev whitelist.
    extra = _json.loads(_corpus(+3.0, days=5, start="2026-11-20", seed=9))["races"]
    for r in extra:
        r["meeting"] = dev["races"][0]["meeting"] if r is extra[0] else r["meeting"]
    seen = []
    def collect(arm, meetings):
        seen.extend(meetings)
        return dev["races"] + extra
    doc = _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                          direction="model_over", collect_races=collect)
    assert set(seen) == {r["meeting"] for r in dev["races"]}
    assert doc["fit"]["races"] == len(dev["races"]) and doc["fit"]["max_date"] < "2026-11-20"
    assert doc["fit"]["source"] == "prerace_snapshot"


def test_freeze_once_never_refits(tmp_path):
    raw = _corpus(-0.8)
    calls = []
    def fit():
        calls.append(1)
        return _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                               direction="model_over", collect_races=_collector(raw))
    sha1, _ = _ra.freeze_once(tmp_path, _compiled(), fit)
    sha2, doc = _ra.freeze_once(tmp_path, _compiled(), fit)
    assert sha1 == sha2 and len(calls) == 1 and doc["weights"]


def test_freeze_once_is_exclusive_across_processes(tmp_path):
    import multiprocessing
    ctx = multiprocessing.get_context("fork")
    raw = _corpus(-0.8)
    def worker(q, scale):
        def fit():
            import time
            doc = _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                                  direction="model_over", collect_races=_collector(raw))
            time.sleep(0.3)
            doc["weights"] = {k: v * scale for k, v in doc["weights"].items()}
            return doc
        q.put(_ra.freeze_once(tmp_path, _compiled(), fit)[0])
    q = ctx.Queue()
    ps = [ctx.Process(target=worker, args=(q, s)) for s in (1.0, 2.0)]
    for p in ps: p.start()
    for p in ps: p.join(30)
    got = {q.get(timeout=5), q.get(timeout=5)}
    assert len(got) == 1
    assert len(list((tmp_path / "learning" / "frozen" / "au-new").glob("*.json"))) == 1


@_pytest.mark.parametrize("old", ["EXP-20261126-01", "EXP-20261201-05", "EXP-20261201-07"])
def test_existing_arm_ids_cannot_be_reused(old):
    from au_registered_arm import compile_au_arm
    with _pytest.raises(ValueError, match="existing arms"):
        compile_au_arm({"arm_id": old, "dsl": {"domain": "au", "template_id": "days_ind",
                        "cohort": ["days:隔 36–89 日"], "direction": "model_over", "params": {}}})


def _snapshot(folder, files):
    folder.mkdir(parents=True)
    entries = []
    for name, data in files.items():
        (folder / name).write_bytes(data)
        entries.append({"name": name, "bytes": len(data), "sha256": _hashlib.sha256(data).hexdigest()})
    (folder / "manifest.json").write_text(_json.dumps({"created_at": "2026-09-01T00:00:00+10:00", "files": entries}))


def test_snapshot_seal_verified(tmp_path):
    good = tmp_path / "s1"
    _snapshot(good, {"Race_1_Logic.json": b"{}", "Meeting_Auto_Scoring.csv": b"a,b\n"})
    assert len(_ra.verify_snapshot_dir(good)) == 64
    (good / "Meeting_Auto_Scoring.csv").write_bytes(b"a,b,c\n")
    with _pytest.raises(ValueError, match="hash mismatch"):
        _ra.verify_snapshot_dir(good)
    extra = tmp_path / "s2"
    _snapshot(extra, {"Race_1_Logic.json": b"{}"})
    (extra / "Race_2_Logic.json").write_bytes(b"{}")              # unlisted file
    with _pytest.raises(ValueError, match="differ"):
        _ra.verify_snapshot_dir(extra)


def test_seal_is_atomic_on_publish_failure(tmp_path, monkeypatch):
    doc = {"arm_id": "au-new", "weights": {"days36_89": -0.2}}
    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(_ra.os, "link", boom)
    with _pytest.raises(OSError):
        _ra.seal_frozen(tmp_path, doc)
    folder = tmp_path / "learning" / "frozen" / "au-new"
    assert list(folder.iterdir()) == []                            # no partial .json, temp removed
    monkeypatch.undo()
    sha = _ra.seal_frozen(tmp_path, doc)                           # recovers cleanly
    assert _ra.load_frozen(tmp_path, "au-new", sha)["weights"] == doc["weights"]


def test_pinned_core_returns_only_the_verified_snapshot(tmp_path):
    class Core:
        def select_prerace_snapshot(self, *a, **k):
            return ("B", 2, 3)
        def load_prediction_rows(self, path, platform):
            return {"path": path}
    (tmp_path / "manifest.json").write_text('{"files": []}')
    pinned = _ra.PinnedSnapshotCore(Core(), (tmp_path, 1, 3))
    assert pinned.select_prerace_snapshot("anything", "au") == (tmp_path, 1, 3)
    assert pinned.load_prediction_rows(tmp_path, "au") == {"path": tmp_path}


@pytest.mark.parametrize('meeting', ['2026-08-11_Test', '../2026-08-10_Test', '2026-08-10_../x'])
def test_fit_rejects_unsafe_meeting_before_collector(meeting):
    raw = _json.loads(_corpus(-1))
    raw['races'][0]['meeting'] = meeting
    with pytest.raises(ValueError, match='invalid AU dev meeting'):
        fit_weights(compile_au_arm(manifest()), _json.dumps(raw).encode(), fit_cutoff='2026-12-01',
                    born='2026-12-02T00:00:00Z', direction='model_over',
                    collect_races=lambda *a: pytest.fail('collector called'))


@pytest.mark.parametrize('case', ['snapshot', 'manifest', 'results', 'outside'])
def test_collector_rejects_links_before_read(tmp_path, monkeypatch, case):
    import corpus_paths
    from types import SimpleNamespace
    from datetime import datetime, timezone, timedelta
    root = tmp_path / 'corpus'
    folder = root / '2026-06-01_Test'
    snaproot = folder / '_prediction_snapshots'
    snaproot.mkdir(parents=True)
    outside = tmp_path / 'outside'
    _snapshot(outside, {'Race_1_Auto_Scoring.csv': b'a,b'})
    snap = snaproot / 's1'
    if case == 'snapshot':
        snap.symlink_to(outside, target_is_directory=True)
    else:
        _snapshot(snap, {'Race_1_Auto_Scoring.csv': b'a,b'})
    if case == 'manifest':
        (snap / 'manifest.json').unlink()
        (snap / 'manifest.json').symlink_to(outside / 'manifest.json')
    result = folder / 'Race_Results_test.json'
    if case == 'results':
        result.symlink_to(outside / 'manifest.json')
    else:
        result.write_text('{}')
    now = datetime.now(timezone.utc)
    selected = outside if case == 'outside' else snap
    core = SimpleNamespace(SNAPSHOT_DIRS=('_prediction_snapshots',),
        select_prerace_snapshot=lambda *a: (selected, now, now + timedelta(hours=1)),
        find_existing_results_file=lambda *a: result)
    import wongchoi_paths as paths
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(corpus_paths, 'corpus_roots', lambda *_: [root])
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: core)
    monkeypatch.setattr(_ra.F, 'collect_meeting', lambda *a: pytest.fail('unsafe input reached collector'))
    with pytest.raises(ValueError):
        _ra.snapshot_races(_ra.as_arm(_compiled()), [folder.name])


@pytest.mark.parametrize('case', ['archive_parent', 'offload_parent'])
def test_collector_rejects_linked_ancestors_before_selection(tmp_path, monkeypatch, case):
    import wongchoi_paths as paths
    from types import SimpleNamespace
    root = tmp_path / 'corpus'
    root.mkdir()
    name = '2026-08-10_Test'
    outside = tmp_path / 'outside'
    outside.mkdir()
    if case == 'archive_parent':
        (outside / name).mkdir()
        (root / 'Archive').symlink_to(outside, target_is_directory=True)
    else:
        folder = root / name
        folder.mkdir()
        (outside / 'au' / name / '_prediction_snapshots').mkdir(parents=True)
        paths.snapshot_offload_marker(folder).write_text(_json.dumps({'archive_relpath': f'au/{name}/_prediction_snapshots'}))
        (tmp_path / 'linked').symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(paths, 'SNAPSHOT_ARCHIVE_ROOT', tmp_path / 'linked')
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: SimpleNamespace(SNAPSHOT_DIRS=('_prediction_snapshots',),
        select_prerace_snapshot=lambda *a: pytest.fail('unsafe path reached selector')))
    with pytest.raises(ValueError, match='symlink'):
        _ra.snapshot_races(_ra.as_arm(_compiled()), [name])


@pytest.mark.parametrize('unstable', [False, True])
def test_snapshot_relocation_during_selection_is_retried(tmp_path, monkeypatch, unstable):
    import corpus_paths
    import wongchoi_paths as paths
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    root, archive = tmp_path / 'corpus', tmp_path / 'archive'
    name = '2026-06-01_Test'
    folder = root / name
    local = folder / '_prediction_snapshots'
    remote = archive / 'au' / name / '_prediction_snapshots'
    _snapshot(local / 's1', {'Race_1_Auto_Scoring.csv': b'a,b'})
    remote.parent.mkdir(parents=True)
    paths.snapshot_offload_marker(folder).write_text(_json.dumps({'archive_relpath': f'au/{name}/_prediction_snapshots'}))
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(paths, 'SNAPSHOT_ARCHIVE_ROOT', archive)
    monkeypatch.setattr(corpus_paths, 'corpus_roots', lambda *_: [root])
    now = datetime.now(timezone.utc)
    calls = []
    def select(*_):
        calls.append(1)
        if len(calls) == 1 or unstable:
            (local if local.exists() else remote).rename(remote if local.exists() else local)
        return (local if local.exists() else remote) / 's1', now, now + timedelta(hours=1)
    core = SimpleNamespace(SNAPSHOT_DIRS=('_prediction_snapshots',), select_prerace_snapshot=select,
                           find_existing_results_file=lambda *a: None)
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: core)
    monkeypatch.setattr(_ra.F, 'collect_meeting', lambda *a: ([{'snapshot': 's1'}], {}))
    sources = []
    if unstable:
        with pytest.raises(RuntimeError, match='relocation did not settle'):
            _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources)
        assert len(calls) == 3 and sources == []
    else:
        assert _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources) == [{'snapshot': 's1'}]
        assert len(calls) == 2 and len(sources) == 1


@pytest.mark.parametrize('target_name', ['ordinary.json', 'simulated_holdout.json'])
def test_relocation_probe_rejects_marker_symlink_without_opening(tmp_path, monkeypatch, target_name):
    from types import SimpleNamespace
    from unittest.mock import patch
    import corpus_paths
    import wongchoi_paths as paths

    root = tmp_path / 'corpus'
    name = '2026-06-01_Test'
    folder = root / name
    folder.mkdir(parents=True)
    target = tmp_path / target_name
    target.write_text('{"archive_relpath":"au/secret/_prediction_snapshots"}')
    marker = paths.snapshot_offload_marker(folder)
    marker.symlink_to(target)
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(corpus_paths, 'corpus_roots', lambda *_: [root])
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: SimpleNamespace(
        SNAPSHOT_DIRS=('_prediction_snapshots',),
        select_prerace_snapshot=lambda *_: (None, None, None)))
    sources = []
    with patch.object(paths.os, 'open') as mocked_open:
        with pytest.raises(ValueError, match='symlink'):
            _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources)
        mocked_open.assert_not_called()
    assert sources == []
    marker.unlink()
    assert _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources) == []


def test_offloaded_snapshot_disconnect_during_verification_remains_retryable(tmp_path, monkeypatch):
    import corpus_paths
    import wongchoi_paths as paths
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone

    root, archive = tmp_path / 'corpus', tmp_path / 'archive'
    name = '2026-06-01_Test'
    folder = root / name
    folder.mkdir(parents=True)
    remote = archive / 'au' / name / '_prediction_snapshots'
    snap = remote / 's1'
    _snapshot(snap, {'Race_1_Auto_Scoring.csv': b'a,b'})
    marker = paths.snapshot_offload_marker(folder)
    marker.write_text(_json.dumps({'archive_relpath': f'au/{name}/_prediction_snapshots'}))
    monkeypatch.setattr(paths, 'AU_RACING', root)
    monkeypatch.setattr(paths, 'SNAPSHOT_ARCHIVE_ROOT', archive)
    monkeypatch.setattr(corpus_paths, 'corpus_roots', lambda *_: [root])
    now = datetime.now(timezone.utc)
    core = SimpleNamespace(SNAPSHOT_DIRS=('_prediction_snapshots',),
                           select_prerace_snapshot=lambda *_: (snap, now, now + timedelta(hours=1)),
                           find_existing_results_file=lambda *_: None)
    monkeypatch.setattr(_ra.F.H1, '_core', lambda: core)
    monkeypatch.setattr(_ra.F, 'collect_meeting', lambda *a: ([{'snapshot': 's1'}], {}))
    original = _ra.verify_snapshot_dir
    offline = tmp_path / 'offline'
    def disconnect(path):
        remote.rename(offline)
        return original(path)
    monkeypatch.setattr(_ra, 'verify_snapshot_dir', disconnect)
    sources = []
    with pytest.raises(RuntimeError, match='relocation did not settle'):
        _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources)
    assert sources == [] and marker.is_file() and not (folder / '_prediction_snapshots').exists()
    offline.rename(remote)
    monkeypatch.setattr(_ra, 'verify_snapshot_dir', original)
    assert _ra.snapshot_races(_ra.as_arm(_compiled()), [name], sources) == [{'snapshot': 's1'}]
    assert len(sources) == 1


@pytest.mark.parametrize(('template', 'atom', 'direction', 'shadow'), [
    ('venue_poor', 'venue:同場未上過名', 'model_over', 'EXP-20261201-05'),
    ('third_up', 'prep:休後第三仗', 'model_under', 'EXP-20261201-06'),
    ('trip_cut', 'trip:大幅縮程', 'model_over', 'EXP-20261201-08'),
])
def test_new_templates_match_shadow(template, atom, direction, shadow):
    obj = manifest()
    obj['dsl'].update(template_id=template, cohort=[atom], direction=direction)
    compiled = compile_au_arm(obj)
    assert compiled.same_mechanism_as == shadow
    assert compiled.term == ARMS[shadow].terms[0]


def test_pinned_snapshot_logic_read_rechecks_hash(tmp_path):
    import hashlib
    import json
    raw = b'{"horses":{}}'
    (tmp_path / 'Race_1_Logic.json').write_bytes(raw)
    (tmp_path / 'manifest.json').write_text(json.dumps({'files': [
        {'name': 'Race_1_Logic.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    from au_registered_arm import PinnedSnapshotCore
    core = PinnedSnapshotCore(None, (tmp_path, None, None))
    assert core.read_verified(tmp_path, 'Race_1_Logic.json') == raw
    (tmp_path / 'Race_1_Logic.json').write_bytes(b'changed')
    with pytest.raises(ValueError, match='hash mismatch'):
        core.read_verified(tmp_path, 'Race_1_Logic.json')
