import hashlib
import json

import pytest
import common_time_audit as mod


def fixture(tmp_path):
    root = tmp_path / mod.MEETING
    snap = root / 'Prediction_Snapshots' / 's'
    snap.mkdir(parents=True)
    created = '2026-12-20T05:00:00+08:00'
    times = {'decision_at': created, 'missing': [], 'races': {'1': '2026-12-20T12:30:00+08:00'}}
    horses = {'1': {'horse_name': 'A', 'python_auto': {'ability_score_raw': 20}},
              '2': {'horse_name': 'B', 'python_auto': {'ability_score_raw': 30}}}
    files = []
    for name, value in [('Race_Start_Times.sealed.json', times), ('Race_1_Logic.json', {'horses': horses})]:
        raw = json.dumps(value).encode()
        (snap / name).write_bytes(raw)
        files.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    manifest = {'immutable_prediction_snapshot': True, 'meeting': mod.MEETING,
                'platform': 'hkjc', 'created_at': created, 'files': files}
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    pool = {'pre_race': True, 'scratched': [], 'win_status': 'START_SELL', 'place_status': 'START_SELL',
            'runners': {'1': {'win': 2.0, 'place': 1.2}, '2': {'win': 3.0, 'place': 1.5}}}
    history = {'platform': 'hkjc', 'source': 'bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)',
               'date': '2026-12-20', 'venue': 'ShaTin',
               'snapshots': [{'captured_at': '2026-12-20T06:00:00+08:00', 'races': {'1': pool}}]}
    (root / 'HKJC_Odds_History.json').write_text(json.dumps(history))
    return root, snap, history


def test_number_coverage_and_unknown_names(tmp_path):
    root, _, _ = fixture(tmp_path)
    result = mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    assert result['counts']['number_price_complete_races'] == 1
    assert result['counts']['number_price_complete_runners'] == 2
    assert result['reasons'] == {'name_unavailable': 1}
    assert 'horse_name' not in str(result)


def test_same_time_duplicate_and_scratch_fail_closed(tmp_path):
    root, _, history = fixture(tmp_path)
    history['snapshots'].append(history['snapshots'][0])
    (root / 'HKJC_Odds_History.json').write_text(json.dumps(history))
    with pytest.raises(ValueError, match='duplicate_quote_time'):
        mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    history['snapshots'].pop()
    history['snapshots'][0]['races']['1']['scratched'] = ['1']
    (root / 'HKJC_Odds_History.json').write_text(json.dumps(history))
    out = mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    assert out['reasons'] == {'scratches_present': 1}
    assert out['counts'].get('number_price_complete_races', 0) == 0


def test_name_mismatch_hash_and_first_start(tmp_path):
    root, snap, history = fixture(tmp_path)
    history['snapshots'][0]['races']['1']['runners']['1']['name'] = 'Wrong'
    (root / 'HKJC_Odds_History.json').write_text(json.dumps(history))
    out = mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    assert out['reasons'] == {'runner_name_mismatch': 1}
    (snap / 'Race_1_Logic.json').write_text('{}')
    out = mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    assert out['reasons'] == {'logic_hash_mismatch': 1}


@pytest.mark.parametrize('state', ['absent',None,False,'',{}])
def test_unknown_scratch_state_is_not_zero_withdrawals(tmp_path,state):
    root, _, history = fixture(tmp_path)
    pool = history['snapshots'][0]['races']['1']
    if state == 'absent':
        del pool['scratched']
    else:
        pool['scratched'] = state
    (root / 'HKJC_Odds_History.json').write_text(json.dumps(history))
    out = mod.audit(root, as_of='2026-12-20T07:00:00+08:00')
    assert out['reasons'] == {'unknown_scratches': 1}
    assert out['counts'].get('number_price_complete_races', 0) == 0
