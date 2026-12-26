import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_trial_model_feed as feed
from test_hkjc_model_blend_forward import _snapshot, _result


def logic():
    return {'python_auto_model_blend': {'applied': True}, 'horses': {
        str(n): {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': raw,
                  'model_blend_delta': delta, 'model_blend_p': p}}
        for n, raw, delta, p in [(1, 10, 2, .4), (2, 10, 0, .4), (3, 9, 0, .2), (4, 100, 0, .9)]}}


def setup(meeting):
    snap = _snapshot(meeting)
    data = logic()
    raw = json.dumps(data).encode()
    (snap / 'Race_1_Logic.json').write_bytes(raw)
    manifest = json.loads((snap / 'manifest.json').read_text())
    next(f for f in manifest['files'] if f['name'] == 'Race_1_Logic.json')['sha256'] = hashlib.sha256(raw).hexdigest()
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    (meeting / 'Race_1_Logic.json').write_bytes(raw)
    return data


def test_rankings_ties_and_unapplied():
    result = feed.rankings(logic())
    assert result['top4']['new'] == ['4', '1', '2', '3']
    assert result['top4']['current'] == ['4', '2', '3', '1']
    assert result['top4']['blend'] == ['4', '1', '2', '3']
    assert result['agree_top1'] and not result['agree_top2']
    assert result['horses'][1]['rank_blend'] == 2
    data = logic(); data['python_auto_model_blend']['applied'] = False
    assert feed.rankings(data) is None


def test_past_snapshot_results_and_withdrawal(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    assert 'metrics' not in feed.meeting_feed(meeting, '2026-12-24')['races'][0]
    _result(meeting)
    race = feed.meeting_feed(meeting, '2026-12-24')['races'][0]
    assert race['metrics']['new']['champion']
    assert 'nll' not in race['metrics']['new']
    assert race['metrics']['blend']['nll'] > 0
    payload = feed.build(tmp_path, '2026-12-24')
    assert payload['totals']['races'] == 1
    assert payload['totals']['new']['champion'] == 1
    assert 'odds' not in json.dumps(payload)
    _result(meeting, ('1', '', '3', '退出'))
    assert feed.build(tmp_path, '2026-12-24')['totals']['races'] == 0


def test_today_uses_current_and_empty(tmp_path):
    assert feed.build(tmp_path, '2026-12-23')['meetings'] == []
    meeting = tmp_path / '2026-12-23_ShaTin'
    data = setup(meeting)
    data['horses']['1']['python_auto']['model_blend_p'] = 1
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(data))
    assert feed.meeting_feed(meeting, '2026-12-23')['races'][0]['top4']['new'][0] == '1'
    assert feed.meeting_feed(meeting, '2026-12-24')['races'][0]['top4']['new'][0] == '4'


def test_outcome_counts_dead_heat_in_gold():
    data = logic()
    data['horses']['5'] = {'horse_name': 'Horse5', 'python_auto': {'ability_score_raw': 8, 'model_blend_delta': 0, 'model_blend_p': .8}}
    rows = [{'horse_no': n, 'horse_name': f'Horse{n}', 'pos': p} for n, p in
            [(1, '1 平頭馬'), (2, '1 平頭馬'), (3, '3'), (4, '4'), (5, '5')]]
    data['horses']['1']['python_auto']['model_blend_p'] = 0
    data['horses']['2']['python_auto']['model_blend_p'] = 3
    result = feed._outcome(data, {'results': rows})['new']
    assert result['champion'] and not result['gold']
