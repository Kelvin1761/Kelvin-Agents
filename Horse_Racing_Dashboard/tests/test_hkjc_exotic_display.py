import json
import sys
from pathlib import Path
from types import SimpleNamespace

_SCRIPTS = Path(__file__).resolve().parents[2] / '.agents/skills/hkjc_racing/hkjc_daily_auto'
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
from services.hkjc_exotic_display import attach_exotic


def test_attach_sealed_and_settled_shadow(tmp_path):
    folder = tmp_path / '2026-12-16_ShaTin'
    folder.mkdir()
    meeting = SimpleNamespace(folder_paths={'Kelvin': str(folder)})
    race = {'race_number': 1, 'horses': [{'horse_number': 1}]}
    data = {'races_by_analyst': {'Kelvin': [race]}}
    row = {'combination': [1, 2], 'model_probability': .2, 'market_probability': None, 'odds': None, 'ev': None}
    from hkjc_exotic_shadow import _digest
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00', 'horse_numbers': [1, 2],
        'pools': {'Q': [row], 'QP': [], 'TRIO': []}}}}
    doc = {'schema_version': 1, 'meeting': folder.name, 'prediction': prediction,
           'prediction_sha256': _digest(prediction), 'price_seals': {},
           'settlement': {'rows': [{'race': 1, 'pool': 'Q', 'combo': [2, 1], 'hit': True, 'dividend': 30}]}}
    (folder / 'HKJC_Exotic_Shadow.json').write_text(json.dumps(doc))
    attach_exotic(meeting, data)
    assert race['exotic_shadow']['Q'][0]['dividend'] == 30
    assert race['exotic_shadow']['Q'][0]['hit'] is True
    assert race['horses'] == [{'horse_number': 1}]
    doc['meeting'] = 'wrong'
    (folder / 'HKJC_Exotic_Shadow.json').write_text(json.dumps(doc))
    attach_exotic(meeting, data)
    assert 'exotic_shadow' not in race
