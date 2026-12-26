from datetime import date, timedelta
import sys
from pathlib import Path
import hashlib
import json
import types

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hkjc_scratched_starts_forward import collect, evaluate


def days(n, new=.1, legacy=.2):
    start = date(2026, 12, 17)
    return {(start + timedelta(days=i)).isoformat(): [(new, legacy)] for i in range(n)}


def test_first_30_days_and_direction():
    data = days(30)
    data['2027-03-01'] = [(.9, .1)] * 100
    result = evaluate(data, '2027-03-02')
    assert result['count'] == 30 and result['races'] == 30
    assert result['verdict'] == 'withdraw' and result['ci'][0] > 0
    assert evaluate(days(30, .2, .1), '2027-03-01')['verdict'] == 'keep'
    assert evaluate(days(30, .2, .2), '2027-03-01')['verdict'] == 'keep'
    assert 'verdict' not in evaluate(days(29), '2027-03-01')


def test_sparse_and_invalid_probabilities():
    data = days(30)
    for day in list(data)[1:]:
        data[day] = []
    assert 'verdict' not in evaluate(data, '2027-03-01')
    assert evaluate(data, '2027-03-01')['count'] == 1
    data = days(30)
    data[list(data)[1]] = [(0, .2)]
    with pytest.raises(ValueError):
        evaluate(data, '2027-03-01')


def test_collect_renormalises_and_excludes_control_mismatch(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    snapshot = meeting / 'snapshot'
    snapshot.mkdir()
    rows = [dict(horse_no=n, new_starts=2, legacy_starts=3,
                 new_win_probability=new, legacy_win_probability=old)
            for n, new, old in [(1, .2, .4), (2, .3, .4), (3, .5, .2)]]
    payload = {'meeting': meeting.name, 'races': {'1': rows, '2': rows},
               'control_mismatch': [{'race': '2'}]}
    raw = json.dumps(payload).encode()
    filename = 'HKJC_Scratched_Starts_Shadow.json'
    (snapshot / filename).write_bytes(raw)
    result = {'1': {'results': [{'horse_no': 1, 'pos': '1'}, {'horse_no': 2, 'pos': '2'},
                                 {'horse_no': 3, 'pos': '退出'}]}}
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(
        _meetings=lambda *args: [meeting], _results_races=lambda *args: result))
    monkeypatch.setitem(sys.modules, 'hkjc_shadow_monitor', types.SimpleNamespace(
        _prerace_snapshot=lambda *args: (snapshot, {'files': [{'name': filename, 'sha256': hashlib.sha256(raw).hexdigest()}]})))
    paired = collect(tmp_path, '2026-12-17', '2026-12-17')
    assert paired['2026-12-17'][0] == pytest.approx((.4, .5))
    (snapshot / filename).write_text('{}')
    excluded = {}
    assert collect(tmp_path, '2026-12-17', '2026-12-17', excluded=excluded) == {}
    assert excluded[meeting.name] == 'shadow_hash_mismatch'
    (snapshot / filename).unlink()
    excluded = {}
    assert collect(tmp_path, '2026-12-17', '2026-12-17', excluded=excluded) == {}
    assert excluded[meeting.name] == 'shadow_missing'


def test_only_affected_runner_withdrawn_excludes_day(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-17_ShaTin'
    meeting.mkdir()
    rows = [dict(horse_no=1, new_starts=1, legacy_starts=2, new_win_probability=.5, legacy_win_probability=.5),
            dict(horse_no=2, new_starts=1, legacy_starts=1, new_win_probability=.5, legacy_win_probability=.5)]
    raw = json.dumps({'meeting': meeting.name, 'races': {'1': rows}, 'control_mismatch': []}).encode()
    filename = 'HKJC_Scratched_Starts_Shadow.json'
    (meeting / filename).write_bytes(raw)
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(_meetings=lambda *a: [meeting], _results_races=lambda *a: {'1': {'results': [{'horse_no': 1, 'pos': 'WV'}, {'horse_no': 2, 'pos': '1'}]}}))
    monkeypatch.setitem(sys.modules, 'hkjc_shadow_monitor', types.SimpleNamespace(_prerace_snapshot=lambda *a: (meeting, {'files': [{'name': filename, 'sha256': hashlib.sha256(raw).hexdigest()}]})))
    assert collect(tmp_path, '2026-12-17', '2026-12-17') == {}


def test_day_without_a_proven_publication_is_excluded_but_an_offline_disk_still_stops(tmp_path, monkeypatch):
    from wongchoi_paths import SnapshotArchiveOffline
    meetings = [tmp_path / name for name in ('2027-01-03_ShaTin', '2026-12-17_ShaTin')]
    for meeting in meetings:
        meeting.mkdir()
    from unified_reflector_core import publication
    error = [publication.PublicationUnverified('no receipt')]

    def unproven(*_args):
        raise error[0]
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(
        _meetings=lambda *args: meetings[:1], _results_races=lambda *args: {'1': {'results': [{'horse_no': 1, 'pos': '1'}]}}))
    monkeypatch.setitem(sys.modules, 'hkjc_shadow_monitor', types.SimpleNamespace(_prerace_snapshot=unproven))
    excluded = {}
    assert collect(tmp_path, '2026-12-17', '2027-01-03', excluded=excluded) == {}
    assert excluded == {meetings[0].name: 'publication_unverified'}
    error[0] = SnapshotArchiveOffline('disk')
    with pytest.raises(SnapshotArchiveOffline):
        collect(tmp_path, '2026-12-17', '2027-01-03')
    # 切換日之前照舊：讀唔到就出聲
    error[0] = RuntimeError('broken')
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(
        _meetings=lambda *args: meetings[1:], _results_races=lambda *args: {'1': {'results': [{'horse_no': 1, 'pos': '1'}]}}))
    with pytest.raises(RuntimeError):
        collect(tmp_path, '2026-12-17', '2027-01-03')


def test_collect_does_not_depend_on_core_import_order(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, 'unified_reflector_core', raising=False)
    monkeypatch.setattr(sys, 'path', [p for p in sys.path if 'race_reflector/scripts' not in p])
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(
        _meetings=lambda *a: [], _results_races=lambda *a: {}))
    monkeypatch.setitem(sys.modules, 'hkjc_shadow_monitor', types.SimpleNamespace(_prerace_snapshot=lambda *a: None))
    assert collect(tmp_path, '2026-12-17', '2027-01-03') == {}


def test_forward_retries_other_runtime_failures(tmp_path, monkeypatch):
    meeting = tmp_path / '2027-01-03_ShaTin'
    meeting.mkdir()
    monkeypatch.setitem(sys.modules, 'hkjc_forward_tracker', types.SimpleNamespace(
        _meetings=lambda *a: [meeting], _results_races=lambda *a: {'1': {'results': []}}))
    def broken(*args):
        raise RuntimeError('card temporarily unreadable')
    monkeypatch.setitem(sys.modules, 'hkjc_shadow_monitor', types.SimpleNamespace(_prerace_snapshot=broken))
    with pytest.raises(RuntimeError, match='temporarily unreadable'):
        collect(tmp_path, '2026-12-17', '2027-01-03')
