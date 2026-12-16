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
