import hashlib
import json
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_l200c_forward as f
import hkjc_forward_tracker as tracker


def test_paired_sealed_shadow_and_shared_calibration(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-16_ShaTin'
    snap = meeting / 'snapshot'
    snap.mkdir(parents=True)
    manifest = b'{"immutable_prediction_snapshot": true}'
    (snap / 'manifest.json').write_bytes(manifest)
    shadow = meeting / 'L200C_Shadow' / snap.name / 'L200C_Shadow.json'
    shadow.parent.mkdir(parents=True)
    payload = {'snapshot': snap.name, 'manifest_sha256': hashlib.sha256(manifest).hexdigest(),
               'captured_at': '2026-12-16T01:00:00+00:00', 'races': {'1': {
                   str(i): {'l200c_delta': i * 0.1} for i in range(1, 5)}}}
    shadow.write_text(json.dumps(payload))
    race = {'date': meeting.name[:10], 'meeting': meeting.name, 'race': 1, 'published_at': 'yes',
            'rows': [{'n': i, 'ability': float(i), 'pos': i} for i in range(1, 5)]}
    post = datetime(2026, 12, 16, 2, tzinfo=timezone.utc)
    monkeypatch.setattr(f.M, 'collect', lambda *a, **k: ([race], {}))
    monkeypatch.setattr(f.M, 'meeting_list', lambda *a: [meeting])
    monkeypatch.setattr(f.M, '_core', lambda: type('Core', (), {'first_post_time': staticmethod(lambda _: post)})())
    monkeypatch.setattr(f.M, 'walk_forward', lambda races, platform: {race['date']: {'a': 0, 'alpha': 1, 'gamma': 0}})
    monkeypatch.setattr(f, '_prerace_snapshot', lambda _: (snap, {}))
    monkeypatch.setattr(f, '_first_post_time', lambda _: post)
    assert len(f.paired(tmp_path, '2026-12-16')) == 1
    payload['manifest_sha256'] = 'wrong'
    shadow.write_text(json.dumps(payload))
    assert f.paired(tmp_path, '2026-12-16') == []


def test_freezes_and_notifies_once(tmp_path, monkeypatch):
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == 'l200c_shadow'), minimum=3)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    monkeypatch.setattr(f, 'paired', lambda *a: [('a', -1., 10, 0.), ('b', -1., 10, 0.), ('c', -1., 10, 0.)])
    state, messages = {}, []
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: messages.append(msg) or True)
    assert state['forward_tracker']['judged'][test.key]['verdict'].startswith('可考慮')
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: messages.append(msg) or True)
    assert len(messages) == 1
