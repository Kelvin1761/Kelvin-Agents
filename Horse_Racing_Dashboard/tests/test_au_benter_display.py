import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.au_benter_display import attach_benter


def test_only_settled_betfair_record_attaches(tmp_path):
    horse = {'horse_name': 'Horse A', 'rank': 1}
    data = {'meetings': [{'date': '2026-12-01', 'venue': 'Randwick', 'region': 'au'}],
            'races': {'2026-12-01|Randwick': {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': [horse]}]}}}}
    key = {'day': '2026-12-01', 'meeting': '2026-12-01 Randwick Race 1-8', 'race': 1}
    row = {**key, 'arm': 'bf_t10', 'p': {'Horse A': .4}, 'pi': {'Horse A': .3}, 'f': {'Horse A': .5}}
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(json.dumps(row) + '\n')
    attach_benter(data, tmp_path)
    assert 'benter_stage2' not in horse
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'Horse A'}) + '\n')
    attach_benter(data, tmp_path)
    assert horse['benter_stage2'] == {'combined': .4, 'market': .3, 'model': .5}
    assert horse['rank'] == 1


def test_meeting_day_requires_all_non_void_races(tmp_path):
    horses = [{'horse_name': 'Horse A'}, {'horse_name': 'Horse A'}]
    races = [{'race_number': n, 'horses': [horse]} for n, horse in enumerate(horses, 1)]
    data = {'meetings': [{'date': '2026-12-01', 'venue': 'Randwick', 'region': 'au'}],
            'races': {'2026-12-01|Randwick': {'races_by_analyst': {'Kelvin': races}}}}
    base = {'day': '2026-12-01', 'meeting': '2026-12-01 Randwick Race 1-8'}
    rows = [{**base, 'race': n, 'arm': 'bf_t10', 'p': {'Horse A': .4},
             'pi': {'Horse A': .3}, 'f': {'Horse A': .5}} for n in (1, 2)]
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    results = tmp_path / 'AU_Benter_Stage2_Results.jsonl'
    results.write_text(json.dumps({**base, 'race': 1, 'winner': 'Horse A', 'status': 'matched'}) + '\n')
    attach_benter(data, tmp_path)
    assert all('benter_stage2' not in horse for horse in horses)
    with results.open('a') as f:
        f.write(json.dumps({**base, 'race': 2, 'winner': 'Horse A', 'status': 'matched'}) + '\n')
    attach_benter(data, tmp_path)
    assert all('benter_stage2' in horse for horse in horses)
    results.write_text(json.dumps({**base, 'race': 1, 'winner': 'Horse A'}) + '\n')
    races[1]['abandoned'] = True
    attach_benter(data, tmp_path)
    assert 'benter_stage2' in horses[0]
    assert 'benter_stage2' not in horses[1]
    races[1].pop('abandoned')
    attach_benter(data, tmp_path)
    assert all('benter_stage2' not in horse for horse in horses)


def test_place_arm_settlement_preference_and_fallback(tmp_path):
    horse = {'horse_name': 'Horse A', 'horse_number': 1}
    data = {'meetings': [{'date': '2026-12-01', 'venue': 'Randwick', 'region': 'au'}],
            'races': {'2026-12-01|Randwick': {'races_by_analyst': {'K': [{'race_number': 1, 'horses': [horse]}]}}}}
    key = {'day': '2026-12-01', 'meeting': '2026-12-01 Randwick Race 1-8', 'race': 1}
    base = {**key, 'k': 3, 'field': {'1': 'Horse A'}, 'p': {'Horse A': .4}, 'pi': {'Horse A': .41}, 'f': {'Horse A': .38}}
    bf = {**base, 'arm': 'bf_place_t10'}
    sb = {**base, 'arm': 'sb_place_early'}
    predictions = tmp_path / 'AU_Benter_Stage2.jsonl'
    results = tmp_path / 'AU_Benter_Stage2_Results.jsonl'
    predictions.write_text(''.join(json.dumps(r) + '\n' for r in [bf, sb]))
    win_result = {**key, 'winner': 'Horse A'}
    sb_result = {**key, 'arm': 'sb_place_early', 'status': 'matched', 'k': 3}
    bf_result = {**key, 'arm': 'bf_place_t10', 'status': 'matched', 'k': 3}
    def write_results(rows):
        results.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    write_results([win_result, sb_result])
    attach_benter(data, tmp_path)
    assert horse['benter_place_stage2']['arm'] == 'sb_place_early'
    write_results([win_result, sb_result, bf_result])
    attach_benter(data, tmp_path)
    assert horse['benter_place_stage2']['arm'] == 'bf_place_t10'
    write_results([win_result, sb_result, bf_result, bf_result])
    attach_benter(data, tmp_path)
    assert horse['benter_place_stage2']['arm'] == 'sb_place_early'
    write_results([sb_result, bf_result])
    attach_benter(data, tmp_path)
    assert 'benter_place_stage2' not in horse


def test_sealed_identity_and_normalized_duplicate_names(tmp_path):
    horse = {'horse_name': '  HORSE A (NZ) ', 'horse_number': 1}
    data = {'meetings': [{'date': '2026-12-01', 'venue': 'Randwick', 'region': 'au'}],
            'races': {'2026-12-01|Randwick': {'races_by_analyst': {'K': [{'race_number': 1, 'horses': [horse]}]}}}}
    key = {'day': '2026-12-01', 'meeting': '2026-12-01 Randwick Race 1-8', 'race': 1}
    win = {**key, 'arm': 'bf_t10', 'p': {'Horse A': .4}, 'pi': {'Horse A': .3}, 'f': {'Horse A': .5}}
    place = {**win, 'arm': 'bf_place_t10', 'field': {'1': 'Horse A'}, 'k': 3}
    predictions = tmp_path / 'AU_Benter_Stage2.jsonl'
    results = tmp_path / 'AU_Benter_Stage2_Results.jsonl'
    results.write_text(''.join(json.dumps(r) + '\n' for r in [
        {**key, 'winner': 'Horse A'}, {**key, 'arm': 'bf_place_t10', 'status': 'matched', 'k': 3}]))
    def render(rows):
        predictions.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        attach_benter(data, tmp_path)
    render([win, place])
    assert 'benter_stage2' in horse and 'benter_place_stage2' in horse
    horse['horse_number'] = 2
    render([win, place])
    assert 'benter_stage2' not in horse and 'benter_place_stage2' not in horse
    horse['horse_number'] = 1
    duplicate = {**win, 'p': {'Horse A': .4, 'horse a (NZ)': .2}}
    render([duplicate])
    assert 'benter_stage2' not in horse
    render([win, {**place, 'field': {'1': 'Horse A', '2': 'horse a (NZ)'}}])
    assert 'benter_stage2' not in horse and 'benter_place_stage2' not in horse
    render([win])
    assert 'benter_stage2' in horse
