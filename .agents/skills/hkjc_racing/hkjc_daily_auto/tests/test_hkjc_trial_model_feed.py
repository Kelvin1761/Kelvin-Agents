import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_trial_model_feed as feed
from test_hkjc_model_blend_forward import _snapshot, _result as _base_result


def _result(meeting, positions=('1', '2', '3', '退出')):
    _base_result(meeting, positions)
    path = meeting / '全日賽果.json'
    data = json.loads(path.read_text())
    for row in data['1']['results']:
        row['horse_name'] = f"Horse{row['horse_no']}"
    path.write_text(json.dumps(data))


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
    before = feed.meeting_feed(meeting, '2026-12-24')['races'][0]
    assert 'metrics' not in before
    assert all('result_pos' not in h for h in before['horses'])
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
    assert all('result_pos' not in h for h in feed.meeting_feed(meeting, '2026-12-24')['races'][0]['horses'])


def test_today_uses_current_and_empty(tmp_path):
    assert feed.build(tmp_path, '2026-12-23')['meetings'] == []
    meeting = tmp_path / '2026-12-23_ShaTin'
    data = setup(meeting)
    data['horses']['1']['python_auto']['model_blend_p'] = 1
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(data))
    assert feed.meeting_feed(meeting, '2026-12-23')['races'][0]['top4']['new'][0] == '1'
    assert feed.meeting_feed(meeting, '2026-12-24')['races'][0]['top4']['new'][0] == '4'


def test_verified_results_show_each_horse_position(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    _result(meeting)
    race = feed.meeting_feed(meeting, '2026-12-24')['races'][0]
    assert {h['no']: h['result_pos'] for h in race['horses']} == {'1': '1', '2': '2', '3': '3', '4': '退出'}


def test_result_names_and_null_position_are_not_displayed(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    _result(meeting, ('1', '2', '3', None))
    path = meeting / '全日賽果.json'
    data = json.loads(path.read_text())
    data['1']['results'][0]['horse_name'] = '另一匹馬'
    path.write_text(json.dumps(data))
    horses = {h['no']: h for h in feed.meeting_feed(meeting, '2026-12-24')['races'][0]['horses']}
    assert 'result_pos' not in horses['1']
    assert 'result_pos' not in horses['4']
    assert horses['2']['result_pos'] == '2'


def test_null_result_position_is_not_displayed(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    _result(meeting, ('1', '2', '3', None))
    horses = {h['no']: h for h in feed.meeting_feed(meeting, '2026-12-24')['races'][0]['horses']}
    assert 'result_pos' not in horses['4']


def test_outcome_counts_dead_heat_in_gold(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    data = setup(meeting)
    data['horses']['5'] = {'horse_name': 'Horse5', 'python_auto': {'ability_score_raw': 8, 'model_blend_delta': 0, 'model_blend_p': .8}}
    data['horses']['1']['python_auto']['model_blend_p'] = 0
    data['horses']['2']['python_auto']['model_blend_p'] = .99
    snap = next((meeting / 'Prediction_Snapshots').iterdir())
    raw = json.dumps(data).encode()
    (snap / 'Race_1_Logic.json').write_bytes(raw)
    manifest = json.loads((snap / 'manifest.json').read_text())
    next(f for f in manifest['files'] if f['name'] == 'Race_1_Logic.json')['sha256'] = hashlib.sha256(raw).hexdigest()
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    _result(meeting, ('1 平頭馬', '1 平頭馬', '3', '4', '5'))
    result = feed.meeting_feed(meeting, '2026-12-24')['races'][0]['metrics']['new']
    assert result['champion'] and not result['gold']
