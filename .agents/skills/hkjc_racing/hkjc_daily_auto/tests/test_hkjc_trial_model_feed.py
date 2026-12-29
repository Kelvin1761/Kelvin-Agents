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


def test_rankings_restores_exact_decimal_gap():
    data = logic()
    data['horses']['1']['python_auto'].update(ability_score_raw=68.0679, model_blend_delta=2.0679)
    data['horses']['2']['python_auto'].update(ability_score_raw=65.1872, model_blend_delta=2.1872)
    rows = {r['no']: r for r in feed.rankings(data)['horses']}
    assert rows['1']['current_raw'] - rows['2']['current_raw'] == 3.0


def test_rankings_passes_engine_trial_delta_without_changing_order():
    base = feed.rankings(logic())
    assert all('trial_score_delta' not in r for r in base['horses'])   # 舊資料冇呢欄：唔補 0
    data = logic()
    data['horses']['3']['python_auto']['trial_score_delta'] = 6.7
    data['horses']['2']['python_auto']['trial_score_delta'] = 0.0
    result = feed.rankings(data)
    rows = {r['no']: r for r in result['horses']}
    assert rows['3']['trial_score_delta'] == 6.7 and rows['2']['trial_score_delta'] == 0.0
    assert 'trial_score_delta' not in rows['1']
    assert result['top4'] == base['top4']   # 只係照抄，排名一個都唔變
    for bad in (True, float('nan'), 'x'):
        data['horses']['3']['python_auto']['trial_score_delta'] = bad
        assert feed.rankings(data) is None


def test_rankings_rejects_boolean_numeric_fields_without_crashing():
    for key in ('ability_score_raw', 'model_blend_delta', 'model_blend_p'):
        data = logic()
        data['horses']['1']['python_auto'][key] = True
        assert feed.rankings(data) is None
    assert feed.rankings(logic()) is not None


def test_past_snapshot_results_and_withdrawal(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    before = feed.meeting_feed(meeting, '2026-12-24')['races'][0]
    assert 'metrics' not in before
    assert all('result_pos' not in h for h in before['horses'])
    _result(meeting, ('2', '3', '4', '1'))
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


def test_today_feed_records_the_scores_it_read(tmp_path):
    """dashboard 只認原始分一樣嘅賽卡做同一版；重寫檔案但分數冇變係同一版。"""
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    race = feed.meeting_feed(meeting, '2026-12-23')['races'][0]
    data = logic()
    assert race['score_key'] == feed.score_key({n: h['python_auto']['ability_score_raw'] for n, h in data['horses'].items()})
    (meeting / 'Race_1_Logic.json').write_text(json.dumps({**data, 'note': 'rewritten'}))
    assert feed.meeting_feed(meeting, '2026-12-23')['races'][0]['score_key'] == race['score_key']
    data['horses']['1']['python_auto']['ability_score_raw'] += 0.0001     # 改一個原始分：就係另一版
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(data))
    assert feed.meeting_feed(meeting, '2026-12-23')['races'][0]['score_key'] != race['score_key']
    assert 'score_key' not in feed.meeting_feed(meeting, '2026-12-24')['races'][0]   # 舊賽日用封存，唔同賽卡並排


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


def test_today_outcome_is_not_attached_to_a_different_ranking(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    current = setup(meeting)
    _result(meeting, ('1', '2', '3', '4'))
    assert 'metrics' in feed.meeting_feed(meeting, '2026-12-23')['races'][0]
    current['horses']['1']['python_auto']['ability_score_raw'] = 200
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(current))
    race = feed.meeting_feed(meeting, '2026-12-23')['races'][0]
    assert race['top4']['blend'][0] == '1'
    assert 'metrics' not in race
    assert feed.build(tmp_path, '2026-12-23')['totals']['races'] == 1
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic()))
    assert 'metrics' in feed.meeting_feed(meeting, '2026-12-23')['races'][0]


def test_withdrawn_leader_cannot_be_shown_as_winner(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    setup(meeting)
    _result(meeting, ('1', '2', '3', 'WV-A'))
    race = feed.meeting_feed(meeting, '2026-12-23')['races'][0]
    assert race['top4']['blend'][0] == '4'
    assert 'metrics' not in race
    assert feed.build(tmp_path, '2026-12-23')['totals']['races'] == 1
